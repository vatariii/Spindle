# Background delivery — v0.6.0-alpha.1 (private)

Status: implemented behind an opt-in setting, covered by mock and pure unit
tests. **Not yet validated live in Spindle on Windows.** The underlying
mechanism was validated in standalone pilots (v0.4.x scripts, Stage 6b–10);
those results do not automatically carry over to this integration.

## Why

* v0.5.3 delivered in the background but Apple Music took input focus, and an
  uncertain verification could lead to a repeated insert.
* v0.5.4 protected focus by refusing to touch Apple Music unless it was the
  foreground app, which stopped unattended delivery.
* The pilots showed that a raw `CUIAutomation8` / `IUIAutomation2` client with
  `AutoSetFocus = FALSE`, scoped to the Apple Music window, could search, open
  More, Add to Queue and verify while Chrome or a game stayed in front, with
  no sampled foreground, focus or capture change across 6,152 samples in the
  final run.

## Architecture

| Piece | File | Role |
|---|---|---|
| Durable phases | `spindle/queue_store.py` | `claimed` → `add_in_flight` → `verified` / `quarantined`, per-attempt token, before-snapshot, additive migration, `synchronous=FULL` |
| Worker | `spindle/auto_queue.py` | `_deliver_background`: claim, gated attempt, release only when SQLite proves no Add was committed; circuit breaker; quarantine after repeated failed checks |
| Routing | `spindle/native_queue.py` | `NativeQueueBridge.enqueue_background`, `check_present` routed to the alpha when enabled; legacy path unchanged |
| COM worker | `spindle/uia2/bridge.py` | One MTA thread, serialized calls, timeouts set a stop flag and block new work until the hung call returns; attempt records |
| Client | `spindle/uia2/session.py` | `CUIAutomation8` + `IUIAutomation2`, `AutoSetFocus` read back, safe comtypes import on an MTA thread, single visible unminimized window |
| Attempt | `spindle/uia2/backend.py` | Queue read ×2 → search → navigate (≤1 scroll) → More → Add to Queue resolved ×2 → gate → one Add → verify ×2 |
| Observation | `spindle/uia2/focus.py` | 2 ms sampling + out-of-context WinEvent hooks; guard before every write |
| Rules | `spindle/uia2/matching.py` | Row parsing, variant policy, append verification (pure, unit tested) |

UI changes are limited to one Settings checkbox with an explanation, request
status wording, the pause message and the footer version.

## How focus protection is kept

Game-safe mode used to mean "Apple Music must be in front". The alpha keeps
protection on but checks something different: **nothing Spindle does may move
the foreground, keyboard focus or mouse capture.**

* Before every write (SetValue, submit, scroll, More, Add) the guard compares
  the current state, and all samples since the last check, with the state at
  the start of the attempt. It also checks that the Apple Music window and
  process are unchanged and that `AutoSetFocus` is still off.
* Moved to an Apple Music window → interference: stop, and switch the alpha
  off until the streamer re-enables it. Moved to another app → the streamer
  switched apps: stop before any write, try again later.
* WinEvents from Apple Music (foreground, focus, capture, show) are recorded as
  warnings in every attempt record. In the pilots they clustered right after
  the search submit (foreground and focus) and when the More flyout opened
  (capture), with no matching sampled change. They remain unexplained; they
  are not suppressed and not treated as proof of safety.
* No fallback exists: no input injection, no activation, no ShowWindow, no
  legacy MSAA, no Play Next. A static test checks the alpha package for these
  calls.

## How duplicates are prevented

1. `claim()` marks the request `verifying/claimed` with a fresh token.
2. Pre-Add failures release it back to pending with the same token.
3. Right before Add to Queue, `mark_add_in_flight(token, before_snapshot)`
   commits. If it fails (for example the attempt timed out and the request was
   already released), Add is not invoked.
4. Once `add_in_flight` is committed, SQLite refuses every release. The request
   can only become `queued` (seen in Playing Next), `played`, or be resolved by
   the streamer. After repeated failed checks it is `quarantined` with a
   message asking the streamer to check.
5. The decision comes from the database rather than the adapter's message.
   If an adapter mislabels a committed Add as a clean failure, the request
   still stays in verification (covered by a test).

## Migration and rollback

* Database: new columns are added in place with defaults. Existing
  `verifying` rows keep v0.5.4 semantics (verification only).
* Settings: `background_delivery_alpha` defaults to false; existing installs
  load unchanged. Turning it on clears the compatibility focus-handoff option.
* Rollback: untick the setting. The v0.5.4 game-safe path is untouched. An
  older build ignores the extra columns and the extra setting.

## Known limits

* Strict zero-focus safety is not established; see WinEvents above. Sampling
  cannot rule out changes shorter than the sampling interval.
* Queue scope: Playing Next must already be open with **0–2** upcoming songs,
  all visible. Longer or scrolled queues wait. Playing Next is never opened
  automatically.
* The panel must show its "Playing Next" tab. With "History" selected, Apple
  Music replaces the queue with past songs (`PlayQueueListView`); the alpha
  says so and waits, and never switches tabs itself (confirmed live on
  November 23, 2026).
* AutoPlay has only been seen switched off. With AutoPlay on, the panel layout
  has not been checked; the queue reader fails closed if it does not match,
  and attempt records note the AutoPlay state.
* Apple's public catalog search often lists only the clean edition (for
  example "needy" on *thank u, next*). That label is not treated as a clean
  request; the alpha still looks for the explicit row in Apple Music search.
* Apple Music must be visible and unminimized. One window only.
* Edition: the first visible exact match of the requested variant is used.
  Search cards expose no album or catalog ID. Unlabeled rows are never
  treated as explicit or clean.
* Matching is exact after conservative normalization. Collaborations or
  punctuation that differ from Apple's own strings fail closed.
* If an attempt stops after More was opened, the menu may stay open; the next
  attempt waits until it is closed.
* Playback advancing during an attempt leaves the request uncertain; it is
  resolved by read-only checks or by the streamer, never by another Add.
* English Apple Music UI labels only (for example "Add to Queue",
  "No upcoming songs").
* No game, anti-cheat or policy compatibility is claimed.

## Tests

`python -m pytest -q` runs the full suite (213 tests at the time of writing),
including:

* `tests/test_delivery_phases.py`: gate, tokens, release refusal, quarantine,
  migration.
* `tests/test_uia2_rules.py`: row parsing, variant policy, append
  verification, focus rules.
* `tests/test_uia2_backend.py`: sequencing, guard aborts, gate, single Add,
  outcome mapping, fake UIA tree for queue and menu checks, bridge timeouts.
* `tests/test_background_worker.py`: worker flow, restart, FIFO, breaker,
  quarantine.
* `tests/test_background_settings.py`: settings, Qt dialog, prohibited calls.
* `tests/test_recording_policy.py`: explicit-first catalog choice, `(clean)`.

These use fakes. They do not prove live UI Automation behaviour.

## Manual Windows validation (each run needs explicit approval)

Record the attempt JSON for every run. Never report a strict zero-focus pass
if a warning was recorded.

| # | Scenario | Expect |
|---|---|---|
| 1 | Alpha off, existing flows | Unchanged v0.5.4 behaviour |
| 2 | Chrome canary idle, empty queue | One append, verified; warnings recorded |
| 3 | Chrome active canary (WASD/mouse), 1–2 queued | Append at end; canary shows no blur or pointer-lock loss |
| 4 | Music playing, empty and non-empty queue | Append; playback continues |
| 5 | Same song requested again while queued | Rejected by request policy or reported as already queued; no Add |
| 6 | `(clean)` request; song without explicit version | Clean row / standard row chosen; never a remix or live version |
| 7 | 3+ upcoming songs, Playing Next closed, menu open, minimized | Waits with a clear reason; no write |
| 8 | Alt-tab during an attempt | Stops before Add; retried later; alpha stays on |
| 9 | Close Apple Music mid-attempt; restart Spindle mid-attempt | No duplicate; verification-only after restart |
| 10 | Two requests in quick succession | FIFO order preserved |
| 11 | Packaged build (PyInstaller) | comtypes wrappers generate; alpha starts |

No live game tests, Twitch sends or music changes without separate approval.
