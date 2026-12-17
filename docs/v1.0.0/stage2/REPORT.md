# Spindle v1.0.0 Stage 2: The Definitive Experience — report

Status: **development preview `1.0.0.dev2`, not a release.** Nothing was merged to `main`, tagged
or published, and no Twitch, Apple or Spotify account was touched. F-05 and the release gates
are **not** complete, the memory plateau is **not** verified, and nothing here claims WCAG
conformance, screen-reader support or physical high-DPI behaviour (see "What Stage 2 does not
close").

## Branches and base

| | Commit | Notes |
|---|---|---|
| v0.9.0 (immutable) | `9d66539` | `main` and `origin/main` unchanged |
| `hotfix/v0.9.1-privacy` | `7d767e0` fix, `d00c489` report | unchanged, still separate and unreleased; Stage 1 and Stage 2 contain `7d767e0` |
| `feature/v1.0.0-stage1` | `3a4594f` | unchanged |
| `feature/v1.0.0-stage2` | base `00905fd` (parent `3a4594f`) | version `1.0.0.dev2`, CI push filter gains this branch; packaging still `main` only |

Work was split into seven worktrees from `00905fd` and merged with `--no-ff`:

| Workstream | Branch commit | Merge |
|---|---|---|
| F support bundle and crash dialog | `3fb803d` | `2072f3e` |
| B1 onboarding, B2 Now | `5f1f651` | `2f13b93` |
| E local export | `ee37e43` | `a116616` |
| B4 Channel Points attention | `a006ef8`, `3a11b81` | `bd27a8c` |
| B3 Studio, B6 Activity/Stats, D2 redraws | `6c911e3` | `77f91d6` |
| C compact modes, D1 accessibility | `d15bc42` | `13f433f` |
| B5 Settings, D2 blocklist model | `78d072d` | `452203f` |
| G evidence tool (`tools/stage2_evidence.py`) | `94b4515`, `b528d80` | `ebc2005` |

Then on the branch: `bae6a5a` (tests draw the normal theme when the build machine runs a Windows
contrast theme), the integration fixes below, and `stage2/evidence` (`94b4515`, `b528d80`, merged
as `ebc2005`): the evidence tool and two fixes its renders showed.

## Findings F-01 … F-18

| ID | Disposition | Stage 2 |
|---|---|---|
| F-01 | fixed (0.9.1 hotfix), preserved | No new retention route: local export refuses any non-Apple song, request or cached value inside the exporter; the support bundle holds no song, viewer or ID data; compact players drop late covers by provider and still-serial guards (`test_stage2_export.py`, `test_stage2_support.py`, `test_stage2_compact_a11y.py`). |
| F-02 | fixed, extended | The Now request box clears only if not edited since it was sent; a pasted `!sr …` is requested once; other chat commands are not sent (`test_stage2_onboarding.py`). |
| F-03 | layout done offscreen; **physical check open** | Studio Status has a font-measured floor, Length gives way first, a visible More per row, narrow-window controls step down to icons; Up next 320–440 px; 1100x700 renders. Physical DPI is an owner / Stage 3 check. |
| F-04 | **partly fixed** | Blocklist drawn only while shown; Studio, chat and status lines coalesce to one redraw per pass; hidden pages are not redrawn; hidden compact players leave no timer. The 4-hour plateau is **not** verified. |
| F-05 | **open** | Exact binary, live services, platform/API verification, cross-PC: Stage 3. |
| F-06 | fixed, preserved | The refused-switch / partial-disconnect note now sits above the Spotify fields and stays until the state changes; Now repeats it as a note. |
| F-07 | fixed, preserved | No Twitch worker change except `session_started` on reward subscription; no new interface blocking. |
| F-08 | fixed, preserved | No new polling: progress, export position (capped 1/s) and the micro clock use the existing playback reader. |
| F-09 | fixed, preserved | Unchanged. |
| F-10 | fixed, preserved | Unchanged. |
| F-11 | fixed, preserved | Unchanged; Now and Studio show the signed-out state as a note. |
| F-12 | done offscreen; **visual check open** | Service named in words with link-back in Now, Listen, mini and micro; Spotify uses a neutral ring and "not confirmed"; About names both services and no endorsement. Owner checks on real displays. |
| F-13 | done; **UX check open** | Setup guide on Now from real signals (a saved Client ID is not a connection); legacy Settings dialog routed to the Settings page; reopen from Ctrl+K or About. Owner smoke test in OWNER_CHECKLIST §2. |
| F-14 | fixed, preserved | No Spotify export; cover bounds unchanged. |
| F-15 | fixed, preserved | Settings shows the precedence and limits actually in force (`Settings.limits_for`). |
| F-16 | fixed, preserved | New prefs (`setup_guide`, `setup_progress`, `export_*`) go through the same atomic `ui.json`. |
| F-17 | fixed, preserved | Unchanged. |
| F-18 | fixed / documented | Unchanged; the 0.7.0 limitation stays as documented in 0.9.0. |

## Acceptance S2-01 … S2-15

PASS means built and tested here, offscreen. PARTIAL names what is missing.

| ID | Result | Evidence |
|---|---|---|
| S2-01 Ancestry | PASS | Table above; `main`, hotfix and Stage 1 untouched; `1.0.0.dev2`. |
| S2-02 Onboarding | PASS (offscreen) | `5f1f651`, `383279b`; `test_stage2_onboarding.py`, `test_stage2_evidence.py`; captures 01, 04. |
| S2-03 Now | PASS (offscreen) | `5f1f651`, `b7be56e`, `608c8d3`, `94b4515`; captures 02–04, 19. |
| S2-04 Studio | PASS (offscreen) | `6c911e3`, `383279b`; `test_stage2_studio.py`, `test_stage2_evidence.py`, `test_stage1_reliability.py`; captures 05, 07. |
| S2-05 Redemption attention | PASS, with one limit | `a006ef8`, `3a11b81`; `test_stage2_points.py`; capture 06. Refund/Complete only after Twitch connected with Channel Points on in this run. |
| S2-06 Settings | PASS (offscreen) | `78d072d`, `49c3cff`; `test_stage2_settings.py`; captures 10–13. |
| S2-07 Activity/Stats | PASS, with one limit | `6c911e3`, `94b4515`; captures 08, 09. Studio's history tabs list every provider's rows (each labelled); Stats counts one provider at a time. |
| S2-08 Compact modes | PASS (offscreen) | `d15bc42`; captures 15–17; `tools/stage2_dpi.py` sweep at four simulated scales. Physical displays are an owner check. |
| S2-09 Accessibility | PARTIAL | Shortcuts, focus ring, 4.5:1 text, contrast-theme switch tested; light contrast themes still draw light text on dark; physical DPI, keyboard and Narrator are owner checks. |
| S2-10 Performance | PARTIAL | Hidden blocklist no longer rebuilt, coalesced redraws, no freeze over 250 ms and zero violations in the same-seed run; interface p95 slightly worse than Stage 1 at 10x chat rate (see "Stress run"); no plateau claim. |
| S2-11 Local export | PASS; real-data gate needs owner decision | `ee37e43`; `docs/LOCAL_EXPORT.md`; `test_stage2_export.py`. |
| S2-12 Support bundle | PASS | `3fb803d`; `test_stage2_support.py` (sentinel values across every archive entry). |
| S2-13 Brand and motion | PASS (offscreen) | Lead-in palette unchanged; one interruptible track-change fade; no Spotify-derived theme; before/after captures with the same invented data. |
| S2-14 Regression | PASS | Full suite 0 failures (see "Tests"); changed tests listed with reasons; branch CI below. |
| S2-15 Evidence | PASS | Labelled captures from the final code, manifest with SHA-256 (see "Evidence"). |

## What changed, page by page

- **Now.** Setup guide card (three steps from real state, dismissible, resumable, simulated request
  labelled "nothing is sent"); Requests open/paused pill (keyboard toggle) and a separate Sending
  paused pill; notes that stay while their state lasts (uncertain or failed deliveries, live state
  offline/unknown, provider wait, Twitch problem, refused switch); Up next 320–440 px with
  two-line status and honest wording per service; Activity says it is empty from the first draw.
- **Studio.** Status never clipped; More per row; controls grouped (taking requests, sending,
  clearing, Blocklist link); source and status filters; empty states that say why; Inspector says
  why a request is where it is and what you can do, plus one Channel Points line per paid request;
  Channel Points attention list in the Inspector's place on request. Rows diff instead of reset,
  so selection, focus and scroll stay.
- **Activity / Stats.** Lines labelled by kind (request, confirmed, accepted, seen playing, your
  decision, needs you) with a filter; Stats per provider, a dash for unavailable, grouped; provider
  health labels at least 100 px with a stale-reading explanation.
- **Settings.** Music service, Twitch, Delivery, Request rules, Blocklist, Channel Points,
  Appearance, Local integrations, Support. Spotify state above its fields and setup folded when not
  needed; role precedence with the limits in force; Only while live says offline and unknown are
  both refused; blocklist filter, search, edit, counts, duplicate refusal, broadcaster protection;
  Channel Points facts (eligibility, permission, reward, ownership, cost, refund policy; no token or
  ID).
- **Listen, mini, micro.** Service named in words with link-back; never take focus; one
  interruptible fade ending on the newest song; late covers dropped by guard; nothing runs while
  hidden or with reduced motion.
- **Everywhere.** Window-scoped shortcuts (Ctrl+1…5, Ctrl+, , Ctrl+K, Ctrl+Shift+L, Ctrl+Shift+M,
  F1 lists them); visible focus ring; every text colour at least 4.5:1 over its field; Windows
  contrast themes switch to system colours and follow changes without polling; About names both
  services, version, no endorsement, limits and credits; crash dialog with Keep open / Quit.

## Channel Points: buttons and the ledger

The full mapping is in `docs/CHANNEL_POINTS.md` ("Each button, mapped to the ledger"). In short:
**Refund** (`manual_review`, `refund_held`, Spindle's reward) → `refund_pending`; **Complete**
(`manual_review`, Spindle's reward) → `fulfil_pending`; **Leave to me** → `left_to_streamer`, never
written to Twitch; external rewards get only **Open Twitch reward queue**. Each is one SQLite
compare-and-set on the state, `version` and identity the dialog showed; stale, replayed, other
account, other Client ID or other reward is refused with a sentence. Twitch is written only by the
existing outbox. A Complete never changes the request's delivery status.

## Local export and the support bundle

- Local export: `docs/LOCAL_EXPORT.md` (schema 1, field types, limits, lifecycle, OBS setup,
  example reader). Off by default; Apple Music only, enforced in the exporter; real song data only
  after the streamer's rights acknowledgement; viewer names a separate opt-in; one writer thread,
  atomic per file, generation checked at the swap, position at most once a second, dedup, owned
  files only, no links or network folders followed.
- Support bundle: typed allowlist (`PAYLOAD_SPEC`), full preview before saving, never sent, bounded,
  manifest with SHA-256 and a JSON Schema; a section that fails the allowlist is left out.
- Privacy: new `docs/PRIVACY_LOCAL_FILES.md`; one line added to `docs/SPOTIFY_PRIVACY_AND_TERMS.md`.

## Integration fixes

Found while merging and reviewing the integrated renders:

- *Only while live* told viewers their requests would wait while the live state was unknown; the
  code refuses them. Chat replies, the Twitch status line and the rules summary now say refused
  (`49c3cff`). Stage 1's report described this case as "wait"; the behaviour was refusal.
- The status line said "Automatic requests off" while the Now pill and Studio said "Sending
  paused"; all three now say Sending paused (`b7be56e`).
- Now's Activity column was blank on first run until the first event; it now shows its empty state
  from the start (`608c8d3`).

Found by reading the evidence renders back (`tools/stage2_evidence.py`):

- A long album name on Now was cut mid-letter; it now ends with an ellipsis, the full name in its
  tooltip and accessible name (`94b4515`).
- Activity rows were not measured again when the window narrowed, so a wrapped line ran over the
  next row; the list lays its rows out again on resize (`94b4515`).
- At 1100x700 the setup guide was squeezed to 411 of the 482 px its open step needs (*Twitch
  developer console* cut, *Skip for now* hidden), and the Studio Inspector drew its request journey
  over the Channel Points line. Both keep their full height and scroll inside their own area
  (`383279b`).
- The preview world showed Twitch connected beside an empty Client ID field; it now carries an
  invented Client ID (`b528d80`, tool only).
- Activity still logged "Automatic Apple Music requests disabled." for Sending paused (`fd0abc2`).
- One export test read `state.json` in its own waiting loop without the retry its reader thread
  has, and failed once under load with a Windows sharing error; the exporter itself already retries
  the swap (`c32d4ba`, test only).

## Tests

Measured in this session, offscreen, invented data, in-memory keyring, throwaway profiles:

- Full suite at `29a72d6` (all code; only documents and a label in `tools/stage2_dpi.py` change
  after it): **1,695 passed, 1 skipped, 0 failed**, run as four pytest processes over the test
  files in order (349 + 394 + 458 + 495; 366 s). The skip is the symlink test in
  `test_stage2_export.py` (Windows needs a privilege to create links). Stage 1 ended at 1,436
  passed. An earlier run of the integrated branch at `608c8d3` gave 1,691 passed, 1 skipped; the
  run at `c32d4ba` found one test that still assumed the Inspector's old place (fixed in `29a72d6`).
  A later CI run found one timing-dependent privacy test (see "CI"); its test-only fix adds one
  test, so the suite now has 1,697 tests.
- New Stage 2 test files: 8 (`tests/test_stage2_*.py`, 194 test functions before
  parametrisation: export 41, onboarding 32, points 28, studio 24, compact/a11y 23, settings 22,
  support 20, evidence 4).
- Existing tests changed, each for a behaviour the brief asked to change: `test_stage4_ui`
  (Stats counts one provider at a time and shows a dash for unavailable), `test_stage5_history`
  (history stats read over all providers), `test_stage1_reliability` (Status floor measured from
  the font), `test_stage1_controls_ui` and `test_stage1_live` (Only while live says refused),
  `test_stage1_rewards` (decisions carry the identity shown), `test_rc2_small_window` (the
  Inspector's place mapped through its new scroll area), `test_brand_leadin` (version), and
  `conftest.py` (`SPINDLE_HIGH_CONTRAST=0` so a contrast theme on the build machine does not
  change the expected colours). No test was removed or skipped.

Reported by the worktree implementers on their own branches, not re-measured: support 1,457,
onboarding 1,475, export 1,477 + 1 skipped, points 1,477, studio 1,471, compact 1,492, settings
1,458 passed.

**Test harness memory.** One pytest process for the whole suite grows to several gigabytes: each
test that builds the main window and tears it down keeps about 31 MB on Stage 1 and 36 MB on
Stage 2 (eight windows in a row, measured with the tests' own teardown; the windows' Python
objects stay referenced from signal connections). Spindle itself builds one window per process,
so this is a test-harness cost, not a runtime leak, but it makes a single-process run fragile on
a PC with little free memory. Splitting the run (as above) avoids it; freeing the window in the
shared fixtures is a follow-up.

## Stress run

`tools/stage1_stress.py` unchanged, default arguments, seed 20261216 (3,000 chat commands at 20 a
second with moderator `!block` / `!unblock`, a 2,000-rule blocklist, Clear Pending every 250 ms
racing the delivery worker, about 150 songs kept queued, then 600 Channel Points redemptions with
a third replayed). To compare like with like, Stage 1 (`3a4594f`) and Stage 2 (`c32d4ba`) were run
back to back on the same PC, with nothing else of this work running (CPU about 6 % before the
runs). One run each: the spread between runs is not known. Offscreen, invented data, fake Apple
Music and catalog, Twitch never started, outbound connections refused. Full output: `stress.json`
for each in the evidence ZIP.

| Check | Stage 1 today | Stage 2 |
|---|---|---|
| Requests cleared after their send started | 0 | **0** |
| Songs by a blocked artist sent | 0 | **0** |
| Redemptions tied to two requests | 0 | **0** |
| Outbound connection attempts / unhandled exceptions | 0 / 0 | **0 / 0** |
| Chat replies (accepted / blocklist / other / moderator) | 1,875 / 506 / 499 / 120 | 1,866 / 506 / 508 / 120 |
| Command handling time p50 / p95 / max | 3.0 / 6.9 / 187 ms | 2.8 / 7.0 / 173 ms |
| Interface thread lateness (20 ms timer) p50 / p95 / max | 0.8 / 28.3 / 146 ms | 0.9 / 34.8 / 162 ms |
| Ticks more than 50 ms late | 60 of 6,953 (0.9 %) | 86 of 6,291 (1.4 %) |
| Freezes over 250 ms | none | **none** |
| Channel Points: admitted / marked for refund after Clear | 279 / 279 | 279 / 279 |
| Process private memory, start → end (about 3 min) | 79 → 99 MB | 86 → 104 MB |
| Handles start → end | 372 → 375 | 387 → 390 |

What this shows:

- Correctness under load is unchanged: no delivery-safety violation in either run.
- **No freeze over 250 ms.** Stage 1's report recorded a 286 ms worst tick from rebuilding the
  2,000-rule blocklist after a moderator's `!block`. Stage 2 builds the blocklist only while it is
  shown; the settings worktree measured one `!block` at 23–25 ms on the interface thread before and
  0 ms after with Settings hidden (median), 42–45 ms before and 24–27 ms after with it shown. (Today's
  Stage 1 run did not reproduce the 286 ms worst tick either, so the run-to-run spread is large.)
- **Residual:** at about ten times a busy chat's rate, Stage 2's interface thread is somewhat busier
  than Stage 1's (p95 lateness +6.5 ms, 26 more ticks over 50 ms, 10 % fewer ticks served). Stage 2
  draws more (Python-side Qt objects 788 → 1,108: notes, setup guide, Channel Points line). The
  remaining late ticks come from queue redraws at this chat rate. Not profiled further in Stage 2;
  a follow-up for Stage 3's instrumented run, whose target is p99 30 ms and max 100 ms on the
  final workload.
- Memory and handles over three minutes say nothing about a plateau. This is a stress check, not a
  soak.


## Evidence

`Spindle_v1.0.0_Stage2_Evidence.zip`, outside the repository in the workspace's `handoffs` folder.
Nothing in it was sent anywhere; it is not a Gemini submission.

| Path in the ZIP | What |
|---|---|
| `captures/` | `tools/stage2_evidence.py` renders of the final code, 1440x900 and 1100x700 where they apply: first run, returning user, Spotify (simulator only, neutral), paused and live-unknown, Studio with Inspector and points line, Channel Points attention (needs a look, held refund, external, refunded), Activity, Stats, Settings (Blocklist, Channel Points, Local integrations, Support), support bundle preview, Listen, mini, micro, High Contrast, long title with no cover, crash dialog |
| `captures/after-render/`, `before-render/` | `tools/render_ui.py` with the same arguments and invented data, before (Stage 1 code) and after |
| `captures/dpi/` | `tools/stage2_dpi.py`: every page and Listen at 1100x700, 1440x900 and 1920x1080, plus mini and micro, with sample and long-title/no-cover data, at simulated 100/125/150/200 % (160 images; logical and physical sizes in each name) |
| `captures/manifest.json` | every image: view, logical size, device pixel ratio, physical pixels, capture mechanism (Qt offscreen grab), source commit, SHA-256; before/after pairs with both hashes |
| `captures/contact-sheet.png` | thumbnails of all of the above |
| `stress/` | `stress.json` for Stage 1 (`3a4594f`) and Stage 2, same seed |
| `tests/` | the full-suite logs |
| `REPORT.md`, `OWNER_CHECKLIST.md` | copies of these documents |
| `SHA256SUMS.txt` | SHA-256 of every file in the ZIP |

Every image carries a strip below the window: *SYNTHETIC — offscreen Qt render, invented data.
Not a physical-display capture.* Simulated scaling sets Qt's device pixel ratio; it is not Windows
scaling on a real screen. No credential, token, real account, real song or Spotify data appears.

## Decisions made without the owner

1. **Local export real-data gate**: built, but blank until the streamer ticks a rights
   acknowledgement (default off); sample mode always works. The owner may make it stricter or
   ship sample-only.
2. **No Restart button** in the crash dialog: a second Spindle would collide on the database and
   the single-instance lock. Keep open / Quit (or Close when Spindle could not start).
3. **Build identifier** in the support bundle reads `unknown` until a release build bakes
   `spindle/_build.py` (Stage 3).
4. **Refund and Complete** are offered only after Twitch connected with Channel Points on in this
   run, so the identity can be checked; before that only Leave and the Twitch link.
5. **Studio history tabs** list every provider's rows, each labelled; Stats counts one provider at
   a time.
6. **Shortcuts** are window-scoped only; Ctrl+K moves to the request box on Now from any page (the
   box also takes commands such as `Setup guide`).
7. **Contrast themes**: Spindle follows the Windows contrast theme with system colours and drops
   the album atmosphere; the `SPINDLE_HIGH_CONTRAST` variable forces it on or off (tests use 0).
8. **Settings order** follows the brief, with Appearance before Local integrations and Support.
9. New preferences added by Stage 2 are not in the support bundle's settings allowlist; they can
   be added one by one once their values are typed.

## Remaining gaps

- No Restart after a crash (decision 2).
- Light contrast themes: ivory text is a constant, so some text stays light on dark.
- Channel Points actions only after a Twitch session (decision 4); external rewards stay listed
  until retention removes them; the Studio table has no points badge yet.
- Studio history tabs mix providers (labelled); Now's request thread is not diffed (it redraws once
  per pass).
- Real-data export waits for the owner's decision.

## What Stage 2 does not close

F-05 and every later gate: the exact v1.0.0 binary, real Twitch / Apple Music / Spotify runs,
official API-reference and terms review by the owner, the 4-hour soak (memory plateau), cross-PC
and physical high-DPI checks, Narrator and keyboard checks on a real display, installer, signing,
licence, website and product film (Stage 3).

## CI

- `feature/v1.0.0-stage2` at `0697295` (all code and this report before this CI note): workflow
  "Tests and Windows preview", unit tests on `windows-latest`, **success**
  (https://github.com/vatariii/Spindle/actions/runs/49966215390). The Windows preview package is
  built only on `main`, so it was skipped. Only this branch was pushed; the `stage2/*` worktree
  branches stay local.
- `0865163` (only this CI note added; code identical to `0697295`): **failed**, 1 of 1,696
  (1,694 passed, 1 skipped) (https://github.com/vatariii/Spindle/actions/runs/49967604931). The
  failure was `test_v091_privacy.py::test_a_new_sign_in_drops_covers_and_ignores_answers_stamped_before_it`:
  0.3 s after signing in again, the artwork still was not empty. Cause: the window's own Spotify
  playback reader keeps running in that test; after the new sign-in it reads playback again and
  fetches the current cover under the new sign-in (a new image, stamped with the new cover
  generation), which the app correctly shows. On a busy runner that read landed inside the 0.3 s.
  Reproduced locally every time by waking the reader during the wait; the earlier sign-in's cover
  was gone and was not the image that came back, so this is a test race, not a privacy defect.
  Fix (tests only): that test stops the window's reader before signing in again, and a new test,
  `test_after_a_new_sign_in_only_a_cover_read_under_it_comes_back`, pins the legitimate case (a new
  image, stamped with the new generation). No application code changed. The CI result of the fix
  commit is recorded outside this file (a commit cannot carry its own CI result).
- `hotfix/v0.9.1-privacy`: unchanged, still no CI run of its own (see Stage 1 OWNER_CHECKLIST §1).
- Evidence renders were regenerated at `0697295` with a clean tree (`manifest.json`
  `source_commit`, `source_tree_dirty: false`).

