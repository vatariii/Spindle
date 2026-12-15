# Stage 2 plan

Stage 2 is two tracks. Track A has no Spotify dependency and can start any time. Track B waits
on Spotify's written answer to the question in [POLICY.md](POLICY.md).

## Track A: provider-ready Spindle, with synthetic data only

1. **Scope stored IDs.** Add a `provider` column to `song_requests` with default `apple_music`.
   - Make it a forward-only migration that backs up the database first.
   - Above the storage layer, read and write `TrackRef` instead of a bare `track_id`.
   - Test against an upgraded copy of a real 0.7.0 database.
2. **Engine over the contract.** `CommandEngine` takes a `MusicProvider` rather than `Catalog`.
   Apple Music goes through `providers/apple.py`, which grows from a mapping into an adapter that
   wraps today's `Catalog` and `NativeQueueBridge` unchanged.
   - Clean-only rules treat Rating.UNKNOWN as not clean.
3. **Delivery by capability.** `auto_queue` branches on PLAY_NEXT versus ADD_TO_QUEUE.
   - The Apple path stays as it is: verified Play Next.
   - The add-to-queue path treats ACCEPTED and UNCERTAIN as normal results. Its stated order is approximate.
   - It never resends UNCERTAIN, and offers a person "check" or "forget", as the harness does.
4. **Synthetic end-to-end.** Drive the real engine, store, auto-queue and interface with
   `FakeProvider` set to add-to-queue only, partial queue view and no Play Next. Cover:
   - a duplicate request
   - lost answers
   - a rate limit
   - no device
   - a restart during an uncertain delivery
5. **Interface wording.** Show "Accepted" and "Unknown" truthfully, keep artwork and
   attribution rules per provider, and keep Apple Music's interface unchanged.
6. **Provider selection** (design only until Track B is cleared). A settings choice that is off
   by default, with a clear explanation of what each provider can and cannot do.

**Exit criteria.** All Apple Music regression tests pass. A 0.7.0 database upgrades cleanly and
can be restored from its backup. The synthetic add-to-queue provider passes the end-to-end suite.

## Track B: Spotify in Spindle (only with written authorization)

These steps start only once Spotify's answer is in writing and covers the use:

1. **Choose the route Spotify approves.** That could be the Web API in an approved quota mode, a
   partnership, or Spotify Soloist (an official headless Connect client with a local queue API,
   which is worth evaluating if Spotify points to it).
2. **Move the harness client in.** Move `experiments/spotify_personal` (auth, transport, api, parse,
   provider) into `spindle/providers/spotify/` with the same tests.
   - Remove the "no Spotify in spindle" guard test only in that commit, and replace it with a
     test that Spotify stays off unless the person turns it on.
3. **Add what streamers need.**
   - A setup assistant (Client ID or Spotify's approved alternative, redirect check, Premium and allow-list explanations).
   - Device guidance.
   - Rate-limit and quota messages.
4. **Do the paperwork.** Privacy notice update, data deletion within the required window,
   attribution, and the release note wording. That wording must never suggest that Spotify music
   is licensed for broadcast.
5. **Run the live tests.** Owner-run live tests first, then the five-user development-mode cap
   unless Spotify grants more.

## What waits on whom

| Item | Waiting on |
| --- | --- |
| Live run of the personal harness | Owner: dashboard app, Premium, the checklist in README.md |
| Sending the question to Spotify | Owner (wording drafted in POLICY.md) |
| Track A | Owner's go-ahead. It needs no Spotify answer |
| Track B | Spotify's written authorization |
| Any public mention of Spotify | Spotify's written authorization, plus the owner's licence decision for Spindle |
