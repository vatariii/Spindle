# Background delivery — v0.6.0-alpha.1 (private)

Status: implemented behind an opt-in setting, covered by mock and pure unit
tests. **Partly validated live in Spindle on Windows** (November 23, 2026):
Add to Queue from a restored window and from a minimized window, including
opening a closed Playing Next panel and a collapsed search box, and Play Next
from a minimized window while an album played (three requests confirmed at
the top of Playing Next). **The one-at-a-time line has run live once; its
played detection was broken in that run and has been fixed since, but the
fix is not yet validated live.** The underlying
mechanism was first validated in standalone pilots (v0.4.x scripts,
Stage 6b–10).

> **Changed in 0.8.0.** Background delivery is on by default for a new
> profile, and a profile without the setting gets it on unless it had asked
> Spindle to bring Apple Music to the front. A saved choice is kept. It no
> longer switches itself off: when Apple Music comes to the front during an
> attempt or a check, that step stops as before, the request stays as it was,
> and Spindle tries again about 30 seconds later. Only the person can turn it
> off, in Settings. The sections below describe the alpha; where they say
> "pauses", read "stops that step and waits".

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
| Worker | `spindle/auto_queue.py` | `_deliver_background`: claim, gated attempt, release only when SQLite proves no Add was committed; circuit breaker; quarantine after repeated failed checks. `_waiting_for_previous_request`: one request at a time |
| Routing | `spindle/native_queue.py` | `NativeQueueBridge.enqueue_background`, `check_present` routed to the alpha when enabled; legacy path unchanged |
| COM worker | `spindle/uia2/bridge.py` | One MTA thread, serialized calls, timeouts set a stop flag and block new work until the hung call returns; attempt records |
| Client | `spindle/uia2/session.py` | `CUIAutomation8` + `IUIAutomation2`, `AutoSetFocus` read back, safe comtypes import on an MTA thread, single Apple Music window (minimized allowed) |
| Attempt | `spindle/uia2/backend.py` | Queue read ×2 → search → navigate (≤1 scroll) → More → Play Next resolved ×2 → gate → one Play Next → verify ×2. `inspect_queue`: guarded look at Playing Next |
| Observation | `spindle/uia2/focus.py` | 2 ms sampling + out-of-context WinEvent hooks; guard before every write |
| Rules | `spindle/uia2/matching.py` | Row parsing, variant policy, Play Next and append verification (pure, unit tested) |

UI changes are limited to one Settings checkbox with an explanation, request
status wording, the pause message and the footer version. (0.8.0 removed the pause;
see the note at the top.)

## How focus protection is kept

Game-safe mode used to mean "Apple Music must be in front". The alpha keeps
protection on but checks something different: **nothing Spindle does may move
the foreground, keyboard focus or mouse capture.**

* Before every write (SetValue, submit, scroll, More, Play Next) the guard compares
  the current state, and all samples since the last check, with the state at
  the start of the attempt. It also checks that the Apple Music window and
  process are unchanged and that `AutoSetFocus` is still off.
* Moved to an Apple Music window after Spindle's first write in the attempt →
  interference: stop, and switch the alpha off until the streamer re-enables
  it. Exception (after the live test on November 24, 2026, where clicking
  from Spindle into Apple Music switched the alpha off): if Spindle itself
  was in front when the attempt started, or the foreground went to a third
  app (taskbar, Alt+Tab, Start, another window) before reaching Apple Music,
  the streamer opened Apple Music. Spindle writes only into Apple Music, so
  it cannot cause either. The attempt stops the same way and retries later,
  and the alpha stays on. Apple Music jumping straight in front of the
  starting app (for example a game) still switches the alpha off; so does a
  direct click from that app onto a visible Apple Music window, which looks
  the same. Moved to another app, or to Apple Music before any write (reading the
  accessibility tree cannot move focus, so the streamer did it) → treated as
  an app switch: stop before any further write, try again later. Each write is
  timestamped in the attempt record so this split can be audited.
* WinEvents from Apple Music (foreground, focus, capture, show) are recorded as
  warnings in every attempt record. In the pilots they clustered right after
  the search submit (foreground and focus) and when the More flyout opened
  (capture), with no matching sampled change. They remain unexplained; they
  are not suppressed and not treated as proof of safety.
* No fallback exists: no input injection, no activation, no ShowWindow, no
  legacy MSAA. A static test checks the alpha package for these calls, and
  that the only menu items it can ever invoke are Play Next and Add to Queue.

## How duplicates are prevented

1. `claim()` marks the request `verifying/claimed` with a fresh token.
2. Pre-Add failures release it back to pending with the same token. If
   Spindle closes before that release, a background request found in
   `claimed` at the next start is released too: add_in_flight was never
   committed, so Play Next was never sent. (Game-safe requests do not record
   add_in_flight, so a `claimed` one there is still only checked.)
3. Right before Play Next, `mark_add_in_flight(token, before_snapshot)`
   commits. If it fails (for example the attempt timed out and the request was
   already released), Play Next is not invoked.
4. Once `add_in_flight` is committed, SQLite refuses every release. The request
   can only become `queued` (seen in Playing Next), `played`, or be resolved by
   the streamer. After repeated failed checks it is `quarantined` with a
   message asking the streamer to check.
5. The decision comes from the database rather than the adapter's message.
   If an adapter mislabels a committed Add as a clean failure, the request
   still stays in verification (covered by a test).

## Request order: one at a time with Play Next

Add to Queue puts a request after everything already in Playing Next, which
with a long playlist can be hours away. Play Next puts it right after the
current song, but a second Play Next goes in front of the first, so two
requests would play in reverse order. The worker therefore places one request
at a time:

1. The oldest pending request is placed with Play Next and confirmed at the
   top of "Manually Added". Spindle remembers which song was playing then.
2. Later requests stay in Spindle, shown as "In line: goes in when the request
   ahead starts playing". Nothing is sent to Apple Music for them yet.
3. When the placed song starts playing (Windows media information), the
   request is marked played and the next one is placed. Apple Music for
   Windows reports the artist to Windows as "Artist — Album" with an empty
   album (read live on November 23, 2026); Spindle splits that text so the
   exact artist can be matched. Before this fix, no playing request was ever
   recognized, and each one was marked removed by the check in step 4
   (seen in the first live Play Next run).
4. If a different song starts first, Spindle looks at Playing Next with the
   same guarded steps as an attempt (it may open, scroll and close the panel;
   it never searches, opens menus or adds). Still there: keep waiting. Not
   there: the request was skipped or removed, so it is marked removed with a
   note and the next request is placed, unless the requested song has
   started playing during the check, in which case it is marked played.
   Could not tell: look again in 20 seconds. If Apple Music comes to the
   front during the check, the check stops, the request is left unchanged
   and Spindle looks again about 30 seconds later.
5. If the requested song is the one already playing when it was placed,
   Spindle waits for the song to change before counting the requested copy
   as playing.
6. After a restart Spindle does not know which song was playing at placement,
   so it checks Playing Next first.
7. A moment with no song information (usually between two songs) is not a
   song change: Spindle waits instead of looking, and only after a minute
   without song information does it fall back to step 8.
8. If Windows reports no song at all, there is no song change to wait for:
   Spindle looks at Playing Next once a minute instead. A request that has
   gone from Playing Next is then noted as "played, skipped or removed",
   because Spindle cannot tell which.

`NativeQueueBridge.enqueue_background(..., position='end')` (Add to Queue,
confirmed at the end of the queue) is still implemented and tested, but the
worker no longer uses it.

## Migration and rollback

* Database: new columns are added in place with defaults. Existing
  `verifying` rows keep v0.5.4 semantics (verification only).
* Settings: `background_delivery_alpha` defaulted to false in the alpha. Since
  0.8.0 it defaults to true; a saved value is kept, and a profile without the
  key gets it on unless it had asked for Apple Music to be brought to the
  front. Turning it on clears the compatibility focus-handoff option.
* Rollback: untick the setting. The v0.5.4 game-safe path is untouched. An
  older build ignores the extra columns and the extra setting.

## Known limits

* Strict zero-focus safety is not established; see WinEvents above. Sampling
  cannot rule out changes shorter than the sampling interval.
* Queue scope: any length. Only the "Manually Added" list
  (`PlayQueueListViewManual`) is the request queue. Its rows are read in
  list order, including rows scrolled out of view (their text is exposed
  without a position); rows on screen must appear in the same order on
  screen. Before reading, the panel is scrolled to the edge being checked,
  the top for Play Next and the bottom for Add to Queue (SetScrollPercent on
  the panel ScrollViewer, validated while minimized on November 23, 2026, no
  focus events), and the original scroll position is restored afterwards. A
  Play Next is confirmed from the top of the queue: the requested song must
  be first, must not already have been first before, must not also be
  second, and the up to five songs after it must be the first songs from
  before. A request that is already first is not placed again. An Add to
  Queue is confirmed from the end of the queue: the requested song must be
  last, and the up to five songs before it must be the same as the end of
  the queue before the add (or, from an empty queue, the song must appear
  exactly once). Observed:
  adding while an album plays moves the rest of the album into "Manually
  Added" ahead of the request; that is confirmed correctly. A request
  counts as already queued only if it is among the last five songs, so a
  song far back in a long playlist is still added. Virtualization of very
  long queues (hundreds of songs) has not been checked live. While an
  album or playlist plays, Apple Music also lists the rest of it
  (`PlayQueueListView`); that list is ignored however long it is, and when it
  is the only list the manual queue counts as empty. Because History uses
  the same list ID, this requires the Playing Next tab to be positively
  selected (confirmed live on November 23, 2026). A requested song that is
  also later on the playing album or playlist is still added, so it plays
  sooner and again later.
* A closed Playing Next panel is opened with TogglePattern and closed again
  after the attempt; a search box collapsed by a narrow window is revealed
  with "Search_Button" (Invoke) and the sidebar is closed again with
  "Hamburger_Button" only when it reads "Close Navigation". Validated in a
  controlled run on November 23, 2026: no sampled focus change; the search
  button raised Apple Music's usual foreground and focus WinEvents, the
  other steps raised none. Restoring is best effort, guarded like every
  other write, and never changes the request's outcome. Checks (verifying an
  uncertain add, or seeing whether a waiting request is still in Playing
  Next) may open and scroll the panel in the same guarded way and close it
  again; they never search, open menus or add.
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
* One Apple Music window only. It may be minimized: in a controlled run on
  November 23, 2026, Apple Music kept its accessibility tree while minimized
  (189 controls; positions offset near -22,000 but sized and not offscreen),
  opened and closed Playing Next and the collapsed search box, stayed
  minimized throughout, and raised no focus events. A live attempt while
  minimized then searched, scrolled and opened the More menu correctly, but
  the menu was not in the main window: while minimized, WinUI builds it in a
  hidden "PopupHost" window (`Microsoft.UI.Content.PopupWindowSiteBridge`)
  of the Apple Music process. Spindle now searches those popup hosts only
  when the main window has no menu, only hosts that held no menu before the
  More click (a menu left open earlier is never used), and refuses the menu
  if its "Play “title”" item names a different song. Add to Queue from the
  hidden menu was confirmed live on November 23, 2026 (the song appeared in
  Playing Next), and Play Next from it on November 23, 2026 (three requests confirmed). If Apple Music un-minimizes
  after Spindle's first write, that is treated as interference (attempt
  stops; since 0.8.0 Spindle checks Playing Next and does not add it again); if it is restored before any write, the attempt stops
  and retries later. Spindle never restores, minimizes, moves or activates the
  window itself. Apple Music's MiniPlayer window, which appears while the main
  window is minimized, is never targeted.
* Catalog choice (live tests, November 24, 2026): "Break Free (A Capella)"
  tied with "Break Free (feat. Zedd)" and the request was refused as several
  songs; alternate-version titles in brackets (a cappella in any spelling,
  instrumental, sped up, slowed, acoustic, demo and similar, besides live,
  remix and karaoke) now rank lower unless named. "yes and ariana grande
  mariah carey" chose the original over "yes, and? (Remix)" by "Ariana Grande
  & Mariah Carey"; naming a guest artist credited on a recording now lifts
  that penalty for it. Without the guest's name the original is kept.
* Edition: the first visible exact match of the requested variant is used.
  Search cards expose no album or catalog ID. Unlabeled rows are never
  treated as explicit or clean.
* Matching is exact after conservative normalization. Punctuation that
  differs from Apple's own strings fails closed. Between credited artists,
  "&" (Apple's catalog: "Ariana Grande & Mariah Carey") and "," (the Apple
  Music app: "Ariana Grande, Mariah Carey", whose search rows drop the comma
  from their accessible name) are treated alike (live test, November 24,
  2026). Apple Music's song cards for "yes, and? (Remix)" have an
  accessible name with only the lead artist ("yes, and? (Remix) Ariana
  Grande Explicit") while their visible text credits "Ariana Grande, Mariah
  Carey" (read live the same day; the first fix wrongly assumed the text
  also dropped the guest). The name may therefore name only the lead artist
  when the text credits every requested artist; Playing Next rows get the
  same tolerance in the check that their name agrees with their text. As a
  fallback, when no card credits every artist, a card with the exact title
  and the same lead artist is used, marked "artist_credit: lead artist only"
  in the attempt record; now-playing detection accepts the same. The title
  must always match exactly, so "yes, and?" or "yes, and? (extended mix)"
  never stands in for the remix. Spindle's matching was run read-only
  against the live results page and chose the explicit remix card. When a
  search finds no exact song, the attempt record lists up to 12 song rows it
  saw.
* If an attempt stops after More was opened, the menu may stay open; the next
  attempt waits until it is closed.
* Queue rows are compared by title, artist and album, with up to one second
  of difference in the displayed length. Apple Music changed a queued song's
  length from 2:48 to 2:49 between reads during the first successful live
  append (November 23, 2026); the stricter comparison had marked that real
  append as uncertain.
* Right after Playing Next opens or scrolls, rows can overlap or show no
  text for a moment (seen twice in the first live Play Next run; a retry
  8 seconds later read fine). Such reads are repeated up to six times,
  0.3 seconds apart. Only reads are repeated.
* Background delivery does not pause itself (0.8.0). When Apple Music comes
  to the front, the message says which step stopped and that Spindle tries
  again shortly. An un-minimized Apple Music window cannot be told apart from
  a click on it, so the message does not claim Apple Music restored itself.
* For Add to Queue, songs finishing at the top of the queue during an
  attempt no longer make it uncertain, as long as at least one earlier song
  is still there to compare with. For Play Next, a song change during the
  attempt makes it uncertain; if the requested song is already playing, the
  engine counts it as played when the song changes. Anything else unclear stays uncertain and is resolved by
  read-only checks or by the streamer, never by another Add.
* English Apple Music UI labels only (for example "Play Next",
  "No upcoming songs").
* The title bar's permanent "System" menu entry is ignored by structure
  (MenuItem → MenuBar → TitleBar → Apple Music window), not by automation
  IDs. On November 23, 2026 Windows exposed it as `SystemMenuBar`/`TitleBar`
  to Python readers and as `MenuBar`/(blank) inside Spindle.exe, for the same
  window. What triggers the second naming is not known; it could not be
  reproduced outside the running app.
* No game, anti-cheat or policy compatibility is claimed.

## Tests

`python -m pytest -q` runs the full suite (333 tests at the time of writing),
including:

* `tests/test_delivery_phases.py`: gate, tokens, release refusal, quarantine,
  migration.
* `tests/test_uia2_rules.py`: row parsing, variant policy, Play Next and
  append verification, focus rules.
* `tests/test_uia2_backend.py`: sequencing, guard aborts, gate, single Add,
  outcome mapping, fake UIA tree for queue and menu checks, bridge timeouts.
* `tests/test_background_worker.py`: worker flow, restart, FIFO, breaker,
  quarantine, the one-at-a-time line (waiting, skipped requests, unreadable
  queue, restart, no song information).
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
| 3 | Chrome active canary (WASD/mouse), 1–2 queued | Placed next; canary shows no blur or pointer-lock loss |
| 4 | Music playing, empty and non-empty queue | Placed right after the current song; playback continues |
| 5 | Same song requested again while queued | Rejected by request policy or reported as already queued; no Add |
| 6 | `(clean)` request; song without explicit version | Clean row / standard row chosen; never a remix or live version |
| 7 | 3+ upcoming songs, History tab showing, menu open | Waits with a clear reason; no write |
| 7b | Playing Next closed, narrow window, Apple Music minimized | Opens what it needs, adds, closes them; window stays minimized |
| 8 | Alt-tab during an attempt | Stops before Add; retried later; alpha stays on |
| 9 | Close Apple Music mid-attempt; restart Spindle mid-attempt | No duplicate; verification-only after restart |
| 10 | Two requests in quick succession | First placed; second shown "In line" until the first starts playing; both play in request order |
| 10b | Long playlist playing, Apple Music minimized, two requests | Each plays right after the song before it, in request order; window stays minimized |
| 10c | Skip or remove a waiting request in Apple Music | Noticed at the next song change; next request placed |
| 11 | Packaged build (PyInstaller) | comtypes wrappers generate; alpha starts |

No live game tests, Twitch sends or music changes without separate approval.
