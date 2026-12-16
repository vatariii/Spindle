# Spindle v1.0.0 Stage 1: Foundation and Streamer Controls — report

Status: **development preview `1.0.0.dev1`, not a release.** Nothing was merged to `main`, tagged
or published, and no Twitch, Apple or Spotify account was touched. F-05 and the release gates
are **not** complete (see "What Stage 1 does not close").

## Branches and base

| | Commit | Notes |
|---|---|---|
| v0.9.0 (immutable) | `9d66539` | the published release |
| `hotfix/v0.9.1-privacy` | `7d767e0` fix, `d00c489` report | parent `9d66539`; candidate zip built, not published |
| `feature/v1.0.0-stage1` | base `7d767e0`, code head `6d34518` (this report is committed after it) | `merge-base` with the hotfix is `7d767e0` |

The hotfix stays reviewable on its own: the feature branch contains it unchanged as its base.
Work was split into worktrees and merged with `--no-ff`: A4 (Twitch), A5 (playback), B2+B4
(catalog), B5 (Channel Points); A1–A3, A6, A7, B1, B3 and the wiring were done on the branch.

## Findings F-01 … F-18

Dispositions: **fixed** (code and tests here), **partly fixed** (the Stage 1 part is done; the
rest is a named later gate), **open** (a gate for later).

| ID | Disposition | Where | Tests |
|---|---|---|---|
| F-01 | fixed (0.9.1 hotfix) | `SpotifyCovers` generation, window purge on disconnect / switch / sign-in / Client ID change | `test_v091_privacy.py` (deterministic race with a delayed fake fetch). No claim that physical RAM was erased. |
| F-02 | fixed | request box clears only on a saved request (`Reply` carries its id); one reusable feedback timer | `test_stage1_reliability.py` A1 |
| F-03 | partly fixed | Studio table gives up Length first, Status always fits; delivery steps wrap in a scroll area, rows reused | `test_stage1_reliability.py` A2 (1100x700, widths). Offscreen only; physical DPI is Stage 3. |
| F-04 | partly fixed | bounded failed-cover list (500, 120 s retry), 24 MB / 200-entry cover cap, closed HTTP sessions, worker notes pruned, Now page reuses widgets | `test_stage1_lifecycle.py`; stress run below. The memory plateau is **not** verified: that is the exact 4-hour soak (Stage 3). |
| F-05 | open | qualification gap recorded here and in OWNER_CHECKLIST | none: exact v1.0.0 binary, real Twitch/Apple/Spotify runs, official Spotify reference review and cross-PC checks are owner / Stage 3 gates |
| F-06 | fixed | a refused provider switch or disconnect keeps its note until the state changes | `test_stage1_reliability.py` A2 |
| F-07 | fixed | EventSub reader only receives; bounded ordered command queue (256), dedupe, keepalive timeout, one 401 refresh, clean stop | `test_stage1_twitch.py` |
| F-08 | fixed | one Spotify playback reader (`PlaybackFeed` observations), adaptive 4 s / 15 s pace, shared Retry-After pause | `test_stage1_playback.py` (call counts, synthetic 429) |
| F-09 | fixed | delete-and-compact off the interface thread, WAL checkpoint checked, partial failure reported and retried | `test_stage1_storage.py` |
| F-10 | fixed | one long-lived Spotify loop per monitor, generation bump on follow; stale reads dropped | `test_stage1_playback.py` |
| F-11 | fixed | signed-out worker claims / sends / counts nothing, says so once, resumes on the same sign-in | `test_stage1_signed_out.py` |
| F-12 | partly fixed | Lead-in neutral theme, Spotify credit in queue / Listen / About, canonical track links only | `test_stage1_reliability.py`; broader polish is Stage 2 |
| F-13 | partly fixed | Connect Twitch without a Client ID goes to the Settings field (no modal dead end); copy fixed | `test_stage1_reliability.py`; guided onboarding is Stage 2 |
| F-14 | fixed | failed cover retried after 120 s or Spotify's Retry-After; never poisoned permanently | `test_stage1_lifecycle.py` |
| F-15 | fixed | explicit policy at admission (B2) **and** at delivery: a waiting request that no longer qualifies is set aside unsent | `test_stage1_matching.py`, `test_stage1_policy.py` (explicit delivery tests) |
| F-16 | fixed | atomic `ui.json`, newest 20 Inspect reports (only its own files), checked close checkpoint | `test_stage1_hardening.py` |
| F-17 | fixed | 1 MB catalog read cap, versioned user agent, malformed Client ID never saved, old login deleted (refusal said, retried) | `test_stage1_hardening.py` |
| F-18 | fixed / documented | stale feedback timer race fixed (A1); the 0.9.0 database guard still stops Spindle 0.7.0 sending another provider's request | `test_stage1_reliability.py`, `test_v090_corrections.py::test_spindle_0_7_0_cannot_send_a_spotify_request_to_apple_music`. An old app cannot be patched remotely; its own spin/block behaviour remains as documented in 0.9.0. |

## Streamer controls (Workstream B)

**B1 Blocklist** (`spindle/policy.py`, `blocklist.json`, written atomically, at most 5,000 rules).
Artist, song and viewer rules for chat, the request box and Channel Points. Matching is exact
after normalising (NFKC, case, apostrophes, Latin accents, punctuation), never a substring; an
artist rule also matches one named credit ("A & B", "feat. B"). Song rules match the provider ID
or the exact title and artist on any service. Viewer rules follow the Twitch user ID through
renames; the broadcaster cannot be blocked. Checks: blocked viewer and song links before any
search; the found song again under the intake lock; a waiting request at delivery (set aside
"Blocked after it was requested… Not sent."). A request being sent, sent, or uncertain is never
touched. An unreadable file is kept aside (`blocklist.unreadable-<time>.json`) and reported.

**Moderation.** `!block` / `!unblock` are moderator- and broadcaster-only (everyone else gets no
reply). `!block artist NAME`, `!block song` (the current song), `!block song N` (number N in
`!queue`), `!block viewer @name` (only a viewer Spindle has seen; ambiguous names are refused).
When the rule would stop waiting requests the reply says how many and asks for `… confirm`.
`!unblock song TITLE - ARTIST`. Replies say what was blocked and that sent songs stay put.

**B2 Explicit songs** (Allow / Refuse marked explicit / Only marked clean), at admission and
delivery (F-15). **B4 Match confidence**: threshold 0.73 with title evidence, a tie margin
against the strongest different song, version words ("live", "acoustic") respected, links exact.

**B3 Controls.** Studio: *Taking requests / Pause requests* (intake) and *Pause sending /
Resume sending to Apple Music* (delivery) are separate; *Clear N waiting…* lists up to five,
removes only never-sent requests with a compare-and-set per request (a request the worker
claimed meanwhile is kept and counted). Subscriber and VIP limits come from Twitch badges, never
from text (-1 = same as everyone, VIP over subscriber, broadcaster exempt). **Only while live**
(off by default): see below.

**Only while live — where the state comes from.** While the setting is on, the Twitch client
subscribes to `stream.online` and `stream.offline` on its EventSub WebSocket session and reads
Get Streams once per connection (subscribe first, then read, so no change is missed). It never
polls. A `session_reconnect` keeps the subscriptions and the state; any other disconnect, a
revocation or a refusal makes the state *unknown*, and viewers' requests then wait with "Spindle
cannot tell yet whether the stream is live". Turning the setting on while connected starts
watching at once. With the setting off nothing about the stream is asked. (`TwitchClient.
_watch_stream`, `watch_stream`, `_set_live`; `tests/test_stage1_live.py`, 7 tests.)

**B5 Channel Points** (`spindle/channel_points.py`, `docs/CHANNEL_POINTS.md`). Off by default;
Apple Music only.

### Twitch reward eligibility and state model

`availability()` gives one state and one sentence; chat requests are never affected.

| State | When | Effect |
|---|---|---|
| `off` | the streamer has not turned it on | nothing subscribed or asked |
| `unavailable_provider` | Spotify is the active service | disabled: no permission to take paid requests for Spotify |
| `not_eligible` | broadcaster type is not Affiliate / Partner | disabled, says why |
| `no_reward` | no reward chosen | asks to choose or create one |
| `needs_permission` | the login lacks the scope (`channel:read:redemptions` for a reward Spindle only reads, `channel:manage:redemptions` for one it created) | "Allow on Twitch…" |
| `disabled` | Twitch refused or revoked the subscription, or the reward vanished | disabled with the reason |
| `ready` | a reward Spindle's Client ID created | admits; completes after Playing Next confirms; refunds only when Spindle provably did not place the song |
| `ready_external` | another reward | admits; never completes or refunds it |

Per redemption, intake (`received → admitted / refused`) is kept apart from points
(`awaiting → fulfil_* / refund_* / manual_review / refund_held / external → fulfilled / refunded
/ left_to_streamer`). The redemption is recorded before anything else and admitted in the same
SQLite transaction as its request, so a duplicate, replay, reconnect, crash or chat-and-points
overlap admits once. Writes to Twitch go through an outbox committed before sending; an unclear
answer is read back, never written again blindly.

**Wired in Stage 1:** the window builds one coordinator; the Twitch client gets it only when the
setting is on; the extra scope is asked only after the confirmed *Allow on Twitch…* click (a
login that already has it is reused); Settings > Channel Points has the switch, the sentence,
*Show my rewards* (read only), *Create a reward…* (confirmed; adds one "Request a song" reward
whose redemptions wait in Twitch's queue) and automatic refunds; Clear Pending says how paid
requests are handled and reconciles them. **Not wired:** the per-request points line and the
attention list (refund / complete / leave) in the Requests view.

## Evidence: measured here vs reported

Measured in this session:

- Full test suite at `6d34518`, offscreen, run once with nothing else running: **1,436 passed,
  0 failed** in 198 s.
- New Stage 1 test files: 13 (`tests/test_stage1_*.py`, 211 test functions: rewards 48, matching
  35, policy 35, playback 14, reliability 14, twitch 13, controls UI 9, hardening 9, lifecycle 9,
  live 7, points UI 7, storage 6, signed-out 5).
- Stress run (below) and nine offscreen screenshots (evidence ZIP).

Reported by others, not re-measured:

- The B2+B4 and B5 worktree implementers reported their own full-suite runs (1327 and 1276
  passed, each with the one test the base commit already failed, since fixed in `f2d819a`).
- The B5 implementer read the Twitch documentation on 2026-12-16 (read only). Nothing was
  checked against the live Twitch API; current API-reference verification is an owner
  dependency (OWNER_CHECKLIST §4). The same holds for Spotify's reference and terms.

Not claimed: physical high-DPI or Windows scaling (all renders are offscreen), the memory
plateau (needs the 4-hour soak), F-05, or any release gate.

## Stress run

`tools/stage1_stress.py` (offscreen, invented data, fake Apple Music and catalog, Twitch never
started, outbound connections refused): 3,000 chat commands at 20 a second on a background thread
(a moderator `!block` / `!unblock` every 25th, 300 viewers with subscriber and VIP badges), the
delivery worker sending meanwhile, a 2,000-rule blocklist, Clear Pending every 250 ms, songs
finishing so about 150 stay queued, then 600 Channel Points redemptions with a third delivered
twice by Twitch. Default arguments, seed 20261216; the full output is `stress.json` in the
evidence ZIP.

| Check | Result |
|---|---|
| Requests cleared after their send started | **0** |
| Songs by a blocked artist sent | **0** |
| Redemptions tied to two requests (600 + 200 replays) | **0** |
| Outbound connection attempts / unhandled exceptions | **0 / 0** |
| Chat replies | 1,871 accepted, 506 refused by the blocklist, 503 other refusals (duplicates, limits), 120 moderator commands |
| Command handling time | p50 3.4 ms, p95 11.5 ms, max 212 ms |
| Clear Pending | 696 runs, 70 removed, 1 request the worker claimed meanwhile kept |
| Channel Points | 600 recorded, 278 admitted, all 278 cleared ones marked for refund, none completed |
| Interface thread (20 ms timer, 6,295 ticks) | lateness p50 2 ms, p95 39 ms, max 286 ms; 193 ticks (3 %) more than 50 ms late |
| Process | private memory 79 → 98 MB, handles 372 → 375 over about 3 minutes (not a soak) |

The first, unpaced version of the run pushed about 40 commands a second at a queue that only
grew; the interface thread then spent the whole run redrawing. That rate and that queue are far
beyond a stream, so the tool now paces chat and lets songs finish. Its first hitch report led to
the blocklist fix below. **Still open:** one rebuild of a 2,000-rule list after a moderator's
`!block` takes about 250 ms (the worst tick above). The list is rebuilt even when Settings is not
open; rebuilding only when it is shown is a small follow-up. The 3 % of late ticks come from queue
redraws at 20 commands a second, about ten times a busy chat.

## Bugs found and fixed while wiring

- Clear Pending's preview never counted redemptions of a reward Spindle did not create (they are
  recorded as `external`, the preview only looked at `awaiting`), so the dialog could not tell the
  streamer to refund those in Twitch. Fixed in `ChannelPoints.preview_removal`; covered by
  `test_stage1_points_ui.py`. Spindle never refunded them either way.
- The Clear count read the store under the writer lock and could stall the interface for 2 s
  during a write; it now reads the read-only History view.
- A restyle test used a fixed 0.6 s wait; with two more Settings groups it was marginal under
  load. It now waits for the style queue (bounded), as A6 did for its sibling test.
- The Channel Points box sat in the Settings group's row area, which is not restyled in parts,
  so the "styled in parts of a few milliseconds" check failed. It now sits with the other
  extras and restyles with the album.

Found by reviewing the screenshots (all offscreen):

- *Requests paused* kept the green "taking requests" colour: the tone property changed without
  the widget being re-polished. Now amber.
- The Channel Points switches were drawn off while on after a reload (the knob position follows
  the switch's own signal, which loading blocked). Covered by
  `test_the_switches_show_the_saved_state_after_a_reload`.
- At the minimum window size (1100x700) the queue showed one row, the controls wrapped onto two
  lines, and *Open attempt records* was cut off. Chat and Delivery now give way to the queue
  (230 px instead of 129), the sending button reads *Pause sending* / *Resume sending* (the
  player is named in its tooltip and accessible name), and the diagnostics row reserves the
  height its wrapped buttons need.
- Reward lines in Settings were cut off; they wrap now.

Found by the stress run:

- Each blocklist change queued its own full rebuild of the Settings list, so a long run of
  changes cost the square of the list's length: 2,000 rules held the interface thread for about
  4 seconds. Changes that arrive together now rebuild once
  (`test_many_changes_in_a_row_rebuild_the_list_once`). Moderators in chat never come near that
  rate, but the cost was real.

## Decisions made without the owner

1. **Only while live** reads Twitch only while the setting is on (fewer calls; no data asked
   for a feature not in use); unknown state makes viewers' requests wait rather than pass.
2. The Channel Points permission asked by *Allow on Twitch…* is `channel:manage:redemptions`
   until a read-only reward is chosen (then `channel:read:redemptions` is enough). Managing is
   needed to create a reward and to complete or refund; asking once avoids a second sign-in.
3. Turning Channel Points on or off takes effect at the next connection; Settings offers
   *Reconnect Twitch* rather than reconnecting by itself.
4. A reward Spindle did not create is read only: Spindle never completes or refunds it.
5. "Create a reward…" makes one reward, 500 points by default (adjustable), user input required,
   never skipping Twitch's request queue.
6. Blocklist matching is exact after normalising, never fuzzy; viewer rules only for viewers
   Spindle has seen (by Twitch ID), so a typo cannot block a stranger.
7. Moderators can block and unblock; only the broadcaster's own requests are exempt from viewer
   rules (artist and song rules still apply to them).
8. Explicit setting keeps `allow_explicit` in step for older versions reading `settings.json`.
9. CI runs on pushes to `feature/v1.0.0-stage1` (one line in `ci.yml`, as was done for the 0.9.0
   branch); packaging still runs on `main` only. The hotfix branch was left untouched.

## What Stage 1 does not close

F-05 and every later gate: the exact v1.0.0 binary qualification, real Twitch / Apple Music /
Spotify runs, official API-reference and terms review by the owner, the 4-hour soak (memory
plateau), cross-PC and physical high-DPI checks, installer, signing, onboarding (Stage 2).

## CI

- `feature/v1.0.0-stage1` at `ffb517f` (all code and the report before this CI note): workflow
  "Tests and Windows preview", unit tests on `windows-latest`, **success**
  (https://github.com/vatariii/Spindle/actions/runs/49924378637). No package is built off `main`.
- `hotfix/v0.9.1-privacy`: **no CI run.** Its pushes do not start the workflow, and the branch was
  left unchanged rather than given a CI commit. The feature branch's run covers the hotfix code
  together with Stage 1, not on its own; the owner can start it by hand (OWNER_CHECKLIST §1).
