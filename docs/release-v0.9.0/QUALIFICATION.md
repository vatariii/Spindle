# Spindle v0.9.0 release qualification

First pass 15 December 2026; final correction pass 16 December 2026. Branch
`feature/v0.9.0-spotify`, from `main` at `d6eb3dd` (Spindle 0.8.0, tag `v0.8.0`). Scope:
**Spotify through the streamer's own Spotify developer app**, alongside Apple Music, which stays
the default and works as in 0.8.0.

**Verdict: approved by the owner for publishing on 16 December 2026.** The published build is the
final package from `50b5b54` (see [Release record](#release-record)).

- **Final candidate code:** `50b5b54`. The final package `Spindle-v0.9.0-Windows-x64.zip` is
  built from it (see [Candidate package](#candidate-package)). The rc1 package is stale.
- **Owner's live checks:** the owner ran the hands-on checklist and reported **all 11 items
  passed**, against real Spotify and Apple Music (see [Owner's live checks](#owners-live-checks)).
- **Final correction pass:** six corrections the owner asked for after the live checks (see
  [Final correction pass](#final-correction-pass)), with 25 new tests.
- **Passed:** the automated tests (1125), GitHub Actions on the pushed branch (passed on `50b5b54`), and the
  150-minute simulated soak from the first pass, which was not repeated (see [Soak](#soak)).
- **Owner decision on record:** Option B of [PLAN.md section 0](../v0.9.0/PLAN.md#0-the-owners-decision-before-building),
  build and release as opt-in with plain disclosure, chosen on 15 December 2026 with the unresolved
  Spotify policy and distribution risks accepted.

## Owner's live checks

Run by the owner, by hand, and reported on 16 December 2026: **all 11 items of the hands-on
qualification checklist passed.** The areas the owner named:

- live Spotify sign-in (authentication through the owner's own Spotify app);
- song requests;
- queue delivery to Spotify;
- playback detection;
- the compact player modes;
- a Spotify sign-in kept across restarts (persistent authentication);
- switching between Apple Music and Spotify;
- Apple Music delivery.

This is the first evidence against the real services: Spotify's sign-in service and Web API, a real
Spotify account and device, and the Apple Music app. It is the owner's report; the list of 11 items
and any per-step notes are the owner's and are not reproduced here. The owner did not name the
build; the rc1 package (below) was the only candidate available.

The corrections below came after these checks and are covered by automated tests only. They keep
everything the live checks exercised; the visible changes are wording (the chat reply to a Spotify
`!sr`, the Now page count, the privacy text) and what happens after a new sign-in or Client ID.
A short repeat on the final package (sign in, one `!sr`, **Disconnect and delete**) is optional and
the owner's call.

## Final correction pass

| # | Asked for | What was wrong | What 0.9.0 does now | Code |
| :-- | :-- | :-- | :-- | :-- |
| 1 | Retained requests never go to the wrong Spotify account | A waiting Spotify request was sent with whatever sign-in was in use when its turn came. After signing in again (perhaps to another account) or changing the Client ID, requests taken earlier went to the new account | Each interactive sign-in gets a random sign-in id (`spotify@` and 16 hex digits; not an account identifier), saved with the refresh token and kept through token refreshes. Each Spotify request is stamped with it when chat sends it. The worker sends a request only with a token of its own sign-in: one from another sign-in is set aside ("taken with a different Spotify sign-in"), nothing is sent, and the add is refused before any call if the sign-in changes mid-attempt. An add still unresolved from an earlier sign-in is held for the streamer, never checked against the new account's queue, and playback through the new sign-in is not counted as evidence for it. **Wake** sends a set-aside request with the sign-in in use now, because the streamer chose to | `tokens.py`, `auth.py`, `api.py`, `provider.py`, `auto_queue.py`, `queue_store.py`, `commands.py` |
| 2 | Disconnect, deletion, switching and intake atomic where needed | **Disconnect and delete** signed out, deleted the requests and switched to Apple Music as separate steps; a chat request could be taken between the purge and the switch and stay behind. Changing the Client ID was not tied to intake either | `ProviderRuntime.exclusive` runs an action as one step holding the switch lock, the request intake lock and the delivery attempt lock, and can switch provider inside the same step. Disconnect and delete deletes the requests first (if that fails, nothing changes and it says so), then signs out, then switches to Apple Music, all in that step. A Client ID change deletes the old sign-in and sets aside the old app's waiting requests in one step. If a request is being sent for more than 5 seconds, the step is refused and nothing runs | `providers/runtime.py`, `music_service.py` |
| 3 | Credential deletion failures handled correctly | If Windows Credential Manager refused to delete the saved sign-in, Spindle signed out in memory only: after a restart it found the sign-in and used it again. A Client ID change ignored the result of the deletion | A failed deletion is remembered in settings (`spotify_undeleted_sign_ins`, Client IDs only). Spindle never uses that saved sign-in, tries to delete it again at every start, and forgets the note once it is deleted or replaced by a new remembered sign-in. Settings says plainly that it could not be deleted and where to delete it by hand | `music_service.py`, `auth.py`, `account.py`, `settings.py` |
| 4 | Accepted, observed playing and confirmed kept apart | The chat reply said a Spotify request was "accepted" and that Spindle "will add it to Spotify" before anything was sent. The Now count read "songs added to Spotify". The Activity feed showed lines such as "nothing was added to Spotify" (and the same for Apple Music) as confirmed, because they contain "added to" | Chat: "Request #N received: … Spindle will send it to Spotify automatically." Now: "songs Spotify accepted". Activity: Spotify's acknowledgement is its own kind (accepted), a matching song seen playing is playing, Apple Music's read-back is confirmed, and any line saying nothing was added or sent is shown as needing attention. Apple Music's chat replies are unchanged | `commands.py`, `ui.py`, `gui/now.py`, `gui/pages.py` |
| 5 | Privacy notice corrected for Twitch chat | Settings and the privacy notice said nothing from Spotify was sent anywhere but Spotify, yet chat replies post Spotify titles and artists in public Twitch chat, and `!song` names whatever is playing, including the streamer's own picks | Settings, [SPOTIFY_PRIVACY_AND_TERMS.md](../SPOTIFY_PRIVACY_AND_TERMS.md), the release notes and the README now say which commands post what, that chat is public and kept by Twitch under its own terms, and that Disconnect and delete cannot remove messages already posted | `gui/music_settings.py`, docs |
| 6 | Protection against incompatible downgrades | 0.7.0 knows no services and does not check the schema version: it would take a waiting Spotify request and try to place it in Apple Music | 0.9.0 adds a trigger to every database it opens (`song_requests_keep_provider`). It silently ignores the claim 0.7.0 makes (`delivery_backend` 'legacy' or 'uia2') on any request that is not Apple Music, so 0.7.0 cannot send a Spotify request anywhere. The schema version stays 2, so 0.8.0 is not affected | `queue_store.py` |

Consequences the owner should know:

- **A new sign-in sets waiting Spotify requests aside, even to the same account.** Spindle reads no
  Spotify profile, so it cannot tell two sign-ins to one account apart. Token refreshes and restarts
  keep the sign-in; only **Sign in to Spotify** makes a new one. The status line and the request's
  row say what happened, and **Wake** sends it.
- **Requests taken by the rc1 build carry no stamp.** If a profile used with rc1 still has waiting
  Spotify requests, the final build sets them aside at their turn instead of sending them. The
  owner's checks used a throwaway profile, so this only matters for a profile kept from rc1.
- **0.7.0 is blocked, not refused.** With a Spotify request waiting, 0.7.0 still opens the database
  and lists it, but cannot claim it; its worker stops at that request, so Apple Music requests behind
  it wait. Going back to 0.8.0 is unaffected. Use Disconnect and delete before going back to 0.7.0.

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
| Interface | Status panel in Studio, Activity and Settings; counts say "accepted by Spotify" rather than "confirmed"; Delivery settings name the service in use and hide Apple Music's own options while Spotify is in use; neutral colours for Spotify covers | `gui/*`, `ui.py` |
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
| 5 | Store gate and schema | **Partly, by decision.** No schema step; a database guard stops 0.7.0 sending Spotify requests (final pass). See [Database and downgrade](#database-and-downgrade) |
| 6 | Stats and chat commands | **Done.** Counts are labelled per service ("accepted by Spotify"); chat replies use title and artist only, as for Apple Music |
| 7 | `!unrequest` | **Done.** Filters by the service in use |
| 8 | Diagnostics | **Partly.** Spotify writes no diagnostic files. The cap on Apple Music's Inspect files was not added |

## Database and downgrade

0.9.0 keeps the 0.8.0 database layout (schema version 2). There is no database update and no new
backup on first start.

- **0.8.0** reads the database normally. It filters requests by service, so it keeps Spotify
  requests and never sends them.
- **0.7.0** knows no services and does not check the schema version. Before the final pass it
  would have treated a waiting Spotify request as an Apple Music request. Now a trigger that 0.9.0
  adds to the database (`song_requests_keep_provider`) ignores 0.7.0's claim of any request that is
  not Apple Music, so 0.7.0 cannot send it. 0.7.0 still opens the database, lists the request and
  stops at it, so Apple Music requests behind it wait. A test opens a 0.9.0 database with 0.7.0's own
  store (`tests/legacy_v070`) and checks both: the Spotify claim is refused, the Apple Music claim
  still works.

The plan (item 5) asked for a schema step that 0.7.0 and 0.8.0 refuse cleanly. That was **not built**:
a schema step would also lock out 0.8.0, the version users should go back to, and adds a migration
and restore path for one case. The guard covers the harmful part (sending a Spotify request to
Apple Music) without a schema step. The release notes and README say to go back to 0.8.0, not
0.7.0, and to use Disconnect and delete first. **This departs from the plan and is the owner's to
accept or reverse.**

## Tests

Run on Windows 11, Python 3.12, `QT_QPA_PLATFORM=offscreen`:

```
python -m pytest -q -p no:cacheprovider
1125 passed in 143.13s
```

That is the final full run, on the final code. In the first pass the run was 1100 passed in
127.29s.

### Tests for the final correction pass

`tests/test_v090_corrections.py` adds 25 tests, on the Spotify simulator and invented data:

- sign-in ids: made at sign-in, saved with the refresh token and nothing else, kept through a
  refresh, new at a new sign-in; an entry saved before ids existed gets one;
- a token is handed out only for its own sign-in, and a submit for another sign-in is not sent;
- requests stamped at intake; a new sign-in sets the waiting ones aside and sends nothing; Wake
  restamps and sends; a refresh does not set anything aside;
- an add left unresolved by an earlier sign-in is held and its queue never read with the new one;
  playback through the new sign-in counts only for its own requests;
- in the real window: a new Client ID sets the old app's requests aside and they are not sent
  through either app until woken; Disconnect and delete holds the intake and delivery locks while
  it deletes (checked from another thread) and switches in the same step; a failed delete of the
  requests changes nothing; a running send blocks the step and nothing runs;
- a sign-in Credential Manager will not delete: never used after a restart, deletion retried at
  each start until it succeeds, cleared by a new remembered sign-in, reported on a Client ID change;
- the Activity feed kinds for accepted, observed playing, confirmed and nothing-added lines; the
  Spotify chat reply says received, not accepted or added;
- the privacy notice and document name Twitch chat and `!song`;
- 0.7.0's store, opened on a 0.9.0 database, cannot claim a Spotify request but can claim an
  Apple Music one, and the guard is in every database 0.9.0 opens.

Changed existing tests (wording only, plus one test that met the new guard):

- `test_v090_spotify.py`, `test_stage3_findings.py`, `test_synthetic_engine.py`: the deferred chat
  reply for a non-Apple service now says "received"; the Now caption is "songs Spotify accepted".
- `test_stage5_apple_path.py`: a synthetic request claimed with backend 'legacy' is now refused by
  the downgrade guard; the test checks that, then claims it with no backend to reach the settle check
  it is about.
- `tools/spotify_soak.py` accepts either chat wording.

GitHub Actions ("Tests and Windows preview", run 132) **passed** on `50b5b54` (unit tests and
module compile; development branches are not packaged by CI).

Targeted runs during the pass (Spotify, providers, store, engine, Apple Music path, restore and
migration: 367 tests) passed before the full run.

### First pass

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

**Not repeated for the final correction pass.** The corrections don't change what the soak measured:

- The soak's expired sign-ins are access tokens rejected with 401. A refresh keeps the sign-in id,
  so nothing is set aside. The hourly Disconnect and delete deletes every Spotify request before
  signing in again, so there are no older requests for the new sign-in to set aside.
- The delivery path gains one string comparison before a claim and a sign-in check when the token
  is fetched. The database trigger only acts on a claim 0.9.0 never makes.
- Disconnect and delete and the Client ID change now hold the intake and delivery locks while they
  run. A chat request during that moment waits for it, as during a provider switch.
- Every path the soak drove has automated tests on the final code, all passing.

The results below are from the first pass.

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
- Apple Music was driven live by the owner on rc1: Apple Music delivery passed in the owner's checks.
  The final corrections do not change the Apple Music delivery path; the Activity feed fix changes
  how some Apple Music lines are labelled (a line saying nothing was added is no longer shown as
  confirmed).

## Real versus synthetic

| Evidence | Kind |
| :-- | :-- |
| 1125 automated tests | Synthetic. Simulated Spotify, Apple Music and Twitch |
| Soak | Synthetic. Real window and worker, simulated services, offscreen |
| Screenshots of Settings, Studio and the Spotify panel | Offscreen renders, not a physical monitor. Not published |
| Real Spotify sign-in, requests, queue delivery, playback detection, persistent sign-in, switching | **Done by the owner** by hand on rc1: all 11 checklist items passed (owner's report) |
| Real Apple Music delivery, compact player modes | **Done by the owner** by hand on rc1 (owner's report) |
| The final corrections | Synthetic only: automated tests on the final code |
| Real Twitch chat | **Not done by Claude.** OWNER_CHECKLIST.md uses the request box instead |
| Physical display, scaling, other PCs | **Not done** |

## Candidate package

`Spindle-v0.9.0-Windows-x64.zip`, built with `tools/build_candidate.py --version 0.9.0` from
`50b5b54`, the final candidate code. It is kept outside the repository with the other release
builds.

```
21df18fc2a49789e12718ea6c5a9b05b9efb9df03263ff48157d5535cd9468db  Spindle-v0.9.0-Windows-x64.zip
```

- 79.3 MB zipped, 288 files. Windows reports file and product version `0.9.0`.
- It contains no test-only code: no simulated provider, Spotify simulator, soak tool, tests,
  database or settings file. The Spotify modules are in the bundled archive, and a scan of the
  package found no tokens, simulator values or personal paths.
- **Start check:** started for 25 seconds with its profile redirected to a new empty folder, then
  closed from its window. It stayed up and exited with code 0. It created a fresh database (schema 2,
  integrity check ok, with the downgrade guard) in that folder only. It connected nothing: the empty
  profile has no Twitch app and no Spotify app. This is the only time the final package ran; it was
  not used for requests and has not been run against real Spotify.

If anything under `spindle/`, `app.py`, `tools/build_candidate.py`, `tools/spindle.manifest.xml` or
`NOTICE.md` changes after `50b5b54`, this package is stale and must be rebuilt.

### rc1 (stale)

`Spindle-v0.9.0-rc1-Windows-x64.zip` (SHA-256 `949db24fbcca9049b8cc93acdc7aab512fb622629ad50eb5c1df155d7c089a56`),
built from `f3776c1` (code as `255610c`), is the package the owner's live checks used. It is
**stale**: it predates the final corrections. It is labelled stale where it is kept (a `STALE.txt`
beside it) and must not be published.

## Known limitations and open items

- **Spotify's terms.** Spotify has not approved Spindle. Policy §III.5 and §III.10 may forbid the
  Twitch use whoever owns the app. The owner chose to ship as opt-in with disclosure.
- **Unverified API details.** See [the AI-tool gate](#how-this-pass-was-built-and-the-ai-tool-gate).
- **Development-mode apps** work only for the accounts the streamer adds to them.
- **Append only.** Requests play after anything already in the Spotify queue.
- **Held adds block switching.** A request Spotify didn't answer stays held until the streamer marks
  it, and switching waits for that. This is deliberate: Spindle never sends an add twice.
- **A new Spotify sign-in sets waiting Spotify requests aside**, even to the same account (see
  [Final correction pass](#final-correction-pass)). Wake sends them.
- **Twitch Client ID change** leaves the old Twitch token in Credential Manager (use Disconnect
  Twitch).
- **Apple Music Inspect files** have no size cap.
- **Memory in the soak** was still rising slowly after 150 minutes (see [Soak](#soak)).
- **Going back to 0.7.0** with Spotify requests waiting: 0.7.0 cannot send them, but stops at the
  first one, so Apple Music requests behind it wait. Go back to 0.8.0 instead.

## Decisions made without the owner

- No schema step; a database guard against 0.7.0 instead (above).
- Any new interactive Spotify sign-in counts as a different sign-in, since Spindle reads no profile.
- Requests set aside after a sign-in or Client ID change are sent only when the streamer wakes them.
- Finished Spotify requests are kept 5 days, then deleted.
- An unanswered Spotify add is held for the streamer rather than retried.
- Apple Music's delivery options are hidden, not disabled, while Spotify is in use.
- Spotify covers get neutral window colours, so no colours are derived from Spotify artwork.
- Disconnect Twitch was added alongside Disconnect and delete.
- The privacy notice and terms ([SPOTIFY_PRIVACY_AND_TERMS.md](../SPOTIFY_PRIVACY_AND_TERMS.md)) are
  a draft for the owner. They have not been checked against Spotify's terms and are not legal advice.

## Go/no-go

- **Go** from the engineering side: the owner's live checks passed on rc1, and the final code passes
  1125 automated tests, and GitHub Actions passed on it.
- **Pending, needs the owner:**
  1. Review of the final corrections and the final package.
  2. A review of the Spotify code against Spotify's current documentation (the AI-tool gate).
  3. The schema decision (guard instead of a schema step), the 5-day retention, and the privacy and
     terms draft.
  4. Approval to publish. Until then nothing is merged, tagged or released.

## Release record

Approved by the owner on 16 December 2026 ("Approve publishing"), after the final correction pass
and this report. The owner's approval covers items 1, 3 and 4 above. Item 2, a review of the Spotify
code against Spotify's current documentation, was not reported as done; it stays with the owner.

- **Released code:** `50b5b54`. Later commits change only documentation: this report, the release
  notes' checksum and their copy in `docs/releases/v0.9.0.md`.
- **Tests:** 1125 passed locally. CI **success** on `50b5b54` and on `ab07ccd`.
- **Package:** the final package described in [Candidate package](#candidate-package), unchanged:

  | Artifact | Path | Size | SHA-256 |
  | :-- | :-- | --: | :-- |
  | Zip | `releases\v0.9.0\Spindle-v0.9.0-Windows-x64.zip` | 79,307,073 bytes | `21df18fc2a49789e12718ea6c5a9b05b9efb9df03263ff48157d5535cd9468db` |

- The release notes carry the zip's checksum and are copied to `docs/releases/v0.9.0.md`.
- The rc1 package stays stale and is not published.
