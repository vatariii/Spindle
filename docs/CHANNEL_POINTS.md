# Channel Points song requests (Stage 1 B5, Stage 2 B4)

Code: `spindle/channel_points.py`; hooks in `spindle/twitch.py`, `spindle/queue_store.py`
(`admission_hook`) and `spindle/settings.py`. Tests: `tests/test_stage1_rewards.py` (all mocked).

## What Twitch documents (read 2026-12-16)

| Contract | Source |
|---|---|
| EventSub `channel.channel_points_custom_reward_redemption.add`, version `1`; condition `broadcaster_user_id` (required), `reward_id` (optional); needs `channel:read:redemptions` or `channel:manage:redemptions`; event has `id`, `broadcaster_user_id`, `user_id/login/name`, `user_input`, `status` (unknown/unfulfilled/fulfilled/canceled), `reward{id,title,cost,prompt}`, `redeemed_at` | https://dev.twitch.tv/docs/eventsub/reference/channel-points |
| Create Custom Rewards (`POST /helix/channel_points/custom_rewards`, `channel:manage:redemptions`, 403 when not Affiliate/Partner, `is_user_input_required`, `should_redemptions_skip_request_queue`) | https://dev.twitch.tv/docs/api/reference/channel-points |
| Get Custom Reward (`GET`, read or manage scope, `only_manageable_rewards` filters to rewards of the calling Client ID) | same |
| Get Custom Reward Redemption (`GET .../redemptions`, read or manage; "the app used to create the reward is the only app that may get the redemptions") | same |
| Update Redemption Status (`PATCH .../redemptions`, `channel:manage:redemptions`, `status` FULFILLED or CANCELED, only redemptions that are UNFULFILLED, only the creating app; 404 when not among the UNFULFILLED ones) | same |
| Scope descriptions for `channel:read:redemptions` / `channel:manage:redemptions` | https://dev.twitch.tv/docs/authentication/scopes/ |
| `broadcaster_type` in Get Users: `affiliate`, `partner` or empty | https://dev.twitch.tv/docs/api/reference/users |

The pages do not document a 429 for these endpoints; Spindle treats 429 like any Helix rate limit
(`Ratelimit-Reset`).

## Decisions

* **Opt-in.** `channel_points_enabled` is off by default. `twitch.SCOPES` (chat) is unchanged, and
  a stored login is never asked to sign in again unless the streamer clicks to allow Channel Points
  (`TwitchClient(..., extra_scopes=..., ask_extra_scopes=True)`). Until then the feature shows
  "needs permission" and chat keeps working.
* **Least scope.** A reward Spindle only reads needs `channel:read:redemptions`; Spindle's own reward
  (completing, refunding, creating it) needs `channel:manage:redemptions` (`scope_for`).
* **Managed vs external.** Only a reward created by Spindle's Client ID can be completed or refunded.
  Spindle creates one only on the streamer's click (`create_reward`, input required, never skipping
  the request queue) and touches no other reward. Any other reward is external: Spindle takes the
  request and never writes to its redemptions; the interface says "Spindle cannot refund this one".
  A redemption that arrives already FULFILLED (a reward that skips the queue) is treated the same.
* **Eligibility.** Not Affiliate/Partner, a missing permission, a missing reward, a refused
  subscription or a revocation of the redemption subscription each turn Channel Points off with a
  sentence (`ChannelPoints.availability()`); the chat connection is never stopped for them.
* **Apple Music only.** With Spotify active nothing is subscribed, and a redemption that still
  arrives is refused before any search (and refunded if the reward is Spindle's). The ledger's
  admission hook also refuses to tie a non-Apple request to a redemption.

## Identity and exactly-once

`reward_redemptions` is keyed by (broadcaster id, reward id, redemption id) and records the EventSub
message id it first came in. The row is written before the search, so duplicates, replays after a
reconnect and a second window find it and stop. The request is admitted in the same SQLite
transaction that moves the row from `received` to `admitted` (`QueueStore.admission_hook`); a
unique index lets one request belong to one redemption only. A crash between recording and
admitting leaves a `received` row with no request, which is admitted at the next connection
(`resume` / `admit_recorded`). Each attempt is counted before it starts, so after three that never finished (even ones that crashed Spindle) the redemption is refused.

## Points state (kept apart from delivery status)

```
awaiting --(delivery_outcome 'confirmed': Apple Music Playing Next)--> fulfil_pending -> fulfil_sending -> fulfilled
   |--(refused, or removed while pending with nothing sent / every send answered "not added")--> refund_pending -> refund_sending -> refunded
   |        (automatic refunds off: refund_held, the streamer decides)
   '--(marked played without confirmation, uncertain add resolved, request gone)--> manual_review
external: never written to.   left_to_streamer: the streamer chose to handle it in Twitch.
```

* Queue acceptance is not placement: only `delivery_outcome='confirmed'` fulfils. A confirmed song
  that is later removed from Spindle's list is still fulfilled, never refunded.
* `*_pending` is the outbox. Before a write the row is committed as `*_sending`. A timeout, a
  connection reset, a 5xx or an answer without a status leaves it there, and the next pass reads the
  redemption (Get Custom Reward Redemption) instead of writing: FULFILLED/CANCELED is adopted (also
  when the streamer did it in Twitch), UNFULFILLED is written again (at most `MAX_WRITES` writes in
  all), and `MAX_CHECKS` failed reads ask the streamer. Twitch itself refuses to change a redemption
  that is no longer UNFULFILLED, so a points change can never be applied twice.
* 401: the token is renewed once (shared single flight) and the call repeated (Twitch refused before
  acting). A second 401 means the permission was removed: the row goes back to the outbox untouched,
  Channel Points turn off with a sentence, and nothing else is sent. 429 waits for the reset time.
  403 and 400 go to manual review. 404 on a write is read back; 404 on a read (reward deleted) goes to
  manual review.
* Rows taken under another Client ID are never written with the new one (manual review).
* Writes run only while the Twitch client is connected; the outbox is durable across disconnects
  and restarts.

## Schema, backup and rollback

* **Migration.** One new table `reward_redemptions` and two indexes, created with
  `CREATE ... IF NOT EXISTS` the first time `ChannelPoints` is constructed. Stage 2 added one
  column, `version` (bumped by every change to a row); a table made by an earlier 1.0 preview gets
  it with `ALTER TABLE ... ADD COLUMN version INTEGER NOT NULL DEFAULT 0`, keeping every row. `song_requests` and `PRAGMA user_version` (schema 2) are not changed, so no
  upgrade runs and no `.pre-v*.bak` is needed or made: no existing row is rewritten.
* **Rollback.** Spindle 0.8.x/0.9.x open the file normally (same schema version) and ignore the
  extra table. If an older build removes or plays a request meanwhile, this build derives the points
  decision from the request's state when it returns, by the same rules. Spindle 0.7.0 is unaffected
  by the table (its downgrade rules are unchanged).
* **Restore.** Restoring a backup made before the table existed removes the ledger; redemptions not
  yet completed then stay open in the Twitch reward queue (nothing is refunded or completed twice,
  because nothing is known to do).
* **Retention.** Finished rows (viewer name, song text) are deleted 30 days after they finished.

## Hooks for the interface

* Construct `ChannelPoints(store, engine, settings, on_status)` once per window, and pass it to
  `TwitchClient(..., rewards=points)` only when `channel_points_enabled`; for "Allow Channel Points"
  pass `extra_scopes=scope_for(...)`, `ask_extra_scopes=True`.
* Before Clear Pending / Remove: `points.preview_removal(ids)` (one batched read); after:
  `points.requests_changed(ids)`.
* Settings: `points.availability().sentence`; `list_rewards(...)`; `create_reward(...)` on a click.
* Reading (all bounded, read-only): `ledger.for_requests(ids)` returns request id -> redemption in
  one SELECT per 500 ids; `ledger.attention(limit, offset)` returns one page of
  `(redemption, request present)` and the total in one SELECT; `points.status_of(row, present)`
  (or the pure `points_status(row, identity, request_present=...)`) gives a short label, one
  sentence and the valid choices.
* Change notices: `points.add_listener(fn)`; `fn()` runs on the thread that changed the ledger,
  after the commit, and must only schedule work (the window's `PointsFeed` emits a queued signal).
* Decisions: `points.streamer_decides(key, 'refund'|'fulfil'|'leave', shown_points=..., shown_version=...,
  identity=...)` returns a `Decision(ok, sentence, changed)`.

## In the window (Stage 2)

* `gui/points_attention.py`: `PointsFeed` (one per window, `window.points_feed`) keeps a snapshot:
  the redemptions of the listed requests and the first page of the attention list. It reloads,
  coalesced (150 ms), when the ledger changes, when a Twitch or Channel Points status line arrives,
  when Studio's section is shown, or when the Inspector asks about a request it has not looked up;
  painting never reads the database.
* Studio: a **Channel Points** line under the Inspector ("2 to look at, 1 need your choice",
  Show). Shown, the list takes the Inspector's place (selecting a request brings the Inspector
  back), so the 1100x700 window keeps whole lines. It is hidden while Channel Points are off and
  nothing needs attention; on, it says what is going on (needs permission, choose a reward, Twitch
  not connected, nothing needs you, Spotify active with Apple redemptions kept).
* Inspector: one line, "Channel Points: needs a look · 500 points", with the full sentence as its
  tooltip and accessible description. `request_label(ctx, id)` gives the short label for a table
  row (not wired into the table: Studio's table is reworked separately).

### What the attention list holds

| Case | Ledger | Request | Label |
|---|---|---|---|
| decision needed | `manual_review` | any | needs a look |
| refund held (automatic refunds off) | `refund_held` | none (refused) or removed | held for you |
| unclear write being read back | `fulfil_sending` / `refund_sending` | any | completing / refunding |
| external reward, request refused | `external`, intake `refused` | none | external, read only |
| request row missing | not finished, `request_id` set, no `song_requests` row | missing | needs a look / external |
| recorded, not taken yet | intake `received` | none | awaiting |

### Each button, mapped to the ledger

| Shown for | Button | Confirm | Ledger change (one compare-and-set) | Then |
|---|---|---|---|---|
| `manual_review`, `refund_held` of Spindle's reward | Refund N points… | yes | -> `refund_pending` (or `refund_sending` if a write was made before) | outbox writes CANCELED; `*_sending` reads Twitch first |
| `manual_review` of Spindle's reward | Complete… | yes | -> `fulfil_pending` / `fulfil_sending` | outbox writes FULFILLED, same rules |
| `manual_review`, `refund_held` | Leave to me | no (changes nothing in Twitch) | -> `left_to_streamer` | never written to |
| external, left to you, or no permission/identity | Open Twitch reward queue | no | none | opens `twitch.tv/popout/<login>/reward-queue` on the click |

The compare-and-set requires, in SQLite, the points state and `version` the interface showed,
`managed=1`, and for Refund/Complete the current broadcaster id and Client ID (or none recorded).
Before it, the engine refuses with a sentence and changes nothing when the identity the interface
showed (`Identity`: broadcaster id, Client ID, chosen reward and whether Spindle made it, the
manage permission, the Twitch connection counter) differs from the current one, or when the choice
is not valid for the row now. Nothing is offered while a write is in flight or unclear
(`*_pending`, `*_sending`), for an external reward (only the Twitch link), or before Twitch
connected with Channel Points on in this run (only Leave and the link). A repeated or replayed
choice is answered "already done" and writes nothing more. The decision is saved on a worker
thread; Twitch is written only by the outbox (`sync_once`), never from the interface. A streamer's
Complete is not evidence of delivery: `song_requests` is never changed by it, and the interface
says so.

### Identity, provider switch and account change

* `TwitchClient._subscribe_rewards` calls `points.session_started(user_id)` on each connection that
  sets Channel Points up; a dialog shown before it is refused.
* `sync_once` skips (leaves untouched in the outbox) a redemption taken on another Twitch account
  than the connected one; it is sent when that account connects again. Another Client ID still goes
  to manual review (Stage 1).
* Switching to Spotify changes no ledger row: Apple redemptions stay in the list, keep reconciling
  from their requests, and the outbox keeps sending them under their own identity while Twitch is
  connected with Channel Points on. New redemptions are refused (Apple Music only).
* A 401 on a write marks the manage permission refused until the next connection, so the list shows
  "permission unavailable" instead of choices.

### Remaining gaps

* External rewards stay in the list after a refusal until retention removes the row (30 days after
  it last changed): the brief allows only the Twitch link for them, so there is no dismiss.
* With Channel Points switched off, or before Twitch connected in this run, Refund and Complete are
  not offered (Spindle could not check the account); those redemptions wait, or the streamer uses
  Twitch's reward queue.
* The reward queue address is Twitch's popout page; it was not opened during development (no
  network). Without a known login the Twitch dashboard opens instead.
* The Studio table rows do not show a points badge yet (`request_label` is the seam).

## Not verified

No call was made to Twitch. Behaviour against the live API (exact error bodies, 429 headers on these
endpoints, EventSub revocation reasons, `scope` in refresh responses) is per the documentation only.
