# Channel Points song requests (Stage 1 B5, Stage 2 B4, Stage 3 D-06 and D-13; 1.1.0)

Code: `spindle/channel_points.py`; hooks in `spindle/twitch.py`, `spindle/queue_store.py`
(`admission_hook`) and `spindle/settings.py`. Tests: `tests/test_stage1_rewards.py`,
`tests/test_stage2_points.py`, `tests/test_v100_twitch_lifecycle.py`,
`tests/test_v100_points_subscription.py`, `tests/test_v110_request_mode.py`,
`tests/test_v110_spotify_points.py`, `tests/test_v110_mode_screens.py` (all mocked).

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

* **How viewers request songs (1.1.0).** `spindle/request_mode.py`: chat only (`channel_points_enabled`
  off, the default), Channel Points only (`channel_points_only` on as well) or both. With Channel
  Points only, `CommandEngine` answers a viewer's `!sr` with the reward to redeem, or says that
  requests cannot be taken now (`engine.points_open`); it never falls back to free requests. The
  broadcaster and moderators can still use `!sr`, a redemption is passed in with `redeemed=True`, and
  `requests_enabled` off closes both ways. 1.0.0 ignores `channel_points_only` and reads "Channel Points
  only" as "both"; if it saves the settings, the choice is lost.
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
  sentence (`ChannelPoints.availability()`); the chat connection is never stopped for them. Off lasts
  until the next connection, or until another reward is chosen when the refusal was about the reward.
* **Apple Music and Spotify (1.1.0).** The same reward works with whichever service takes requests now.
  The ledger's `provider` column records the service a redemption was admitted with; '' means a row made
  before 1.1.0, which was Apple Music. A redemption for any other service is refused before any search
  (and refunded if the reward is Spindle's).
* **Pasted commands.** One whole `!sr`, `!request` or `!songrequest` in front of what the viewer typed
  (any case, any whitespace after it) is left out of the search (`commands.request_words`).
  `!srlive`, a command further on, links and "(clean)" stay as typed, and the ledger keeps the text as
  it came. Nothing left after it is refused like an empty redemption. The text always goes in as
  the words of a request, never as a moderator's, so no other command can be run from a reward.
* **Everyone's limits.** Subscriber and VIP limits follow the badges on a chat message; a redemption
  event has none, so redemptions follow the values for everyone.

## Identity and exactly-once

`reward_redemptions` is keyed by (broadcaster id, reward id, redemption id) and records the EventSub
message id it first came in. The row is written before the search, so duplicates, replays after a
reconnect and a second window find it and stop. The request is admitted in the same SQLite
transaction that moves the row from `received` to `admitted` (`QueueStore.admission_hook`); a
unique index lets one request belong to one redemption only. A crash between recording and
admitting leaves a `received` row with no request, which is admitted at the next connection of the
same account (`resume` / `admit_recorded`; another account's rows wait, and count no attempt). Each attempt is counted before it starts, so after three that never finished (even ones that crashed Spindle) the redemption is refused.

Recorded redemptions are put in line once on each new connection, after everything (also the live
state) is set up on it, before anything that arrives then; one still in line from the connection
before is not added again.

**'Only while live' and an unknown live state.** While Spindle may still hear whether the stream is
live, a paid request stays `received`, counts no attempt, and a status line says it waits. If Twitch
was busy, it is asked again after 30, 60 and 120 s (or the time Twitch names, up to 15 minutes); with
the answer the waiting ones are taken or refused in order. If Twitch refuses, still says nothing after
four attempts, or ends the live subscription, the connection has no answer to give: paid requests are
then refused with the sentence chat requests get, and Spindle's own reward returns the points. Chat
requests are always answered at once.

## Points state (kept apart from delivery status)

```
awaiting --(Apple Music: 'confirmed' in Playing Next; Spotify: 'accepted')--> fulfil_pending -> fulfil_sending -> fulfilled
   |--(refused, or removed while pending with nothing sent / every send answered "not added")--> refund_pending -> refund_sending -> refunded
   |        (automatic refunds off: refund_held, the streamer decides)
   '--(marked played without confirmation, uncertain add resolved, request gone)--> manual_review
external: never written to.   left_to_streamer: the streamer chose to handle it in Twitch
                              (or, for a refused external redemption, dismissed it here).
```

* Apple Music: queue acceptance is not placement, only `delivery_outcome='confirmed'` fulfils. Spotify
  never says more than that it accepted the add, so `accepted` fulfils there, and only there. A Spotify
  add whose answer was lost is never sent again by Spindle and goes to manual review. If the streamer
  sends it again (Retry anyway), only an accepted later try completes it, and a refused one still leaves
  the points to the streamer: `song_requests.adds_refused` counts the adds answered "not added", and
  points go back only when it accounts for all `attempts`. Earlier versions do not count refusals, so
  more than one add sent by them is left to the streamer too. A placed song
  that is later removed from Spindle's list is still fulfilled, never refunded.
* `*_pending` is the outbox. Before a write the row is committed as `*_sending`. A timeout, a
  connection reset, a 5xx or an answer without a status leaves it there, and the next pass reads the
  redemption (Get Custom Reward Redemption) instead of writing: FULFILLED/CANCELED is adopted (also
  when the streamer did it in Twitch), UNFULFILLED is written again (at most `MAX_WRITES` writes in
  all), and `MAX_CHECKS` failed reads ask the streamer. Twitch itself refuses to change a redemption
  that is no longer UNFULFILLED, so a points change can never be applied twice.
* 401: the token is renewed once (shared single flight) and the call repeated (Twitch refused before
  acting). A second 401 means the permission was removed: the row goes back to the outbox untouched,
  Channel Points turn off with a sentence, and nothing else is sent. A 429 on any of these calls holds
  all of them until the reset time (30 s if Twitch names none this PC's clock can use), also after a
  reconnect; the hold is in memory, so after a restart only the refused row still waits.
  403 and 400 go to manual review. 404 on a write is read back; 404 on a read (reward deleted) goes to
  manual review.
* Rows taken under another Client ID are never written with the new one (manual review).
* Writes run only for the Twitch connection that set Channel Points up, while it lasts (next section);
  the outbox is durable across disconnects and restarts.

## The session: who may write (Stage 3 D-06)

A session is one Twitch connection that set Channel Points up, with its account, Client ID and
granted scopes. `ChannelPoints` holds its owner (the `TwitchClient`) and a number that is never used
twice in a run.

| Event | Session |
|---|---|
| welcome on a new connection (`_subscribe_rewards`) | starts, under a new number; earlier dialogs are stale, an earlier refusal is forgotten and Twitch is asked again |
| Twitch moves the connection (`session_reconnect`) | stays; if the new server never says welcome it ends, and everything is subscribed again |
| closed by Twitch, network lost, keepalive missed | ends; the client keeps trying |
| Disconnect, Reconnect, another Client ID, closing Spindle (`stop`), login revoked | ends at once |
| redemption subscription of the chosen reward revoked, or a write refused with 401 | stays, but nothing is written until the next connection; chat goes on |
| redemption subscription of a reward chosen earlier revoked | nothing changes |

* Ending is idempotent and only the owner can end it, report a refusal or turn Channel Points off, so
  whatever an old client still does late (its `finally`, a slow subscribe, a refused call) cannot
  touch the new session. A client stopped before its thread ran never connects.
* **Decision.** `streamer_decides` compares the identity shown and saves the choice under the session
  lock: it is saved before the session ended, or refused.
* **Dispatch.** `sync_once(client)` only reconciles unless that client owns the session. For each row
  it checks, under the lock, the session number, account, Client ID, permission and the row's state and
  version, and commits `*_sending`. The lock is released before Twitch is called, and the
  session is checked again right before each request (renewing the login can take a while) and before
  the repeat after a 401. If it ended by then nothing is sent and the row returns to `*_pending`
  without counting a write. A request already on its way is not called off: its answer is still
  recorded, and if it is lost the row stays `*_sending` and is read first, under the same account and
  Client ID.
* A notification handled after its connection ended is recorded under the Client ID it came in on.
* Listeners are told once, outside the lock, on the thread that ended the session; the window's
  `PointsFeed` turns that into a queued signal. Refund and Complete leave the screen with it.
* Choosing another reward makes an open dialog stale. Redemptions of the earlier reward are still
  settled, under their own reward id.

## The subscription follows the chosen reward

`TwitchClient._follow_reward` ends with exactly one redemption subscription on the session, for the
chosen reward. It runs at the welcome, and while connected when a reward is chosen or created, Channel
Points are switched on, or the music service changes (`ChannelPoints.follow_reward`); one thread at a
time, never on the interface's.

* The new reward is subscribed first, then the earlier one is deleted (`DELETE
  /helix/eventsub/subscriptions?id=`; 404 counts as gone). A redemption already recorded for the
  earlier reward is still taken and settled.
* A reward that is subscribed on the session is not subscribed again. After an answer that was lost, or a
  5xx (to subscribing or to deleting), and after a 409, the subscriptions are listed: only one that is
  there on this session counts.
* **Ready means confirmed.** `availability()` says "Spindle takes song requests from ..." only for the
  reward Twitch confirmed on this session (`followed`). Until then it is `setting_up` ("Spindle is
  setting up ..."), and without a connection it says so. `eligibility()` is the check of settings,
  service, channel and permission alone.
* **Busy is not refused.** A 429, a 5xx or no answer leaves Channel Points on: the sentence says when
  Twitch is asked again. The wait is `Retry-After`, else for a 429 `Ratelimit-Reset`, else 30 s for a
  429 and 15 s doubling to 5 minutes for the rest. A wait Twitch asked for (at most a day) is kept
  across a reconnect and another choice.
* **Refused is said.** Any other refusal turns Channel Points off with its sentence; Settings then shows
  Reconnect Twitch (or Allow, when the permission is what is missing).
* While Twitch moves the connection nothing is subscribed on the one being left; a choice made then is
  carried out after the new server's welcome.

## Schema, backup and rollback

* **Migration.** One new table `reward_redemptions` and two indexes, created with
  `CREATE ... IF NOT EXISTS` the first time `ChannelPoints` is constructed. Stage 2 added one
  column, `version` (bumped by every change to a row); a table made by an earlier 1.0 preview gets
  it with `ALTER TABLE ... ADD COLUMN version INTEGER NOT NULL DEFAULT 0`, keeping every row. `song_requests` and `PRAGMA user_version` (schema 2) are not changed, so no
  upgrade runs and no `.pre-v*.bak` is needed or made: no existing row is rewritten.
  Stage 3 needed no change: a dismissed redemption is `left_to_streamer` (a state every
  build with the table knows, never in the outbox) on a row with `managed=0`, and the reason says it
  was dismissed.
  1.1.0 adds `provider TEXT NOT NULL DEFAULT ''` in the same way, and `adds_refused INTEGER NOT NULL
  DEFAULT 0` to `song_requests` (no new schema number: earlier versions name the columns they use).
* **Rollback.** Spindle 0.8.x/0.9.x open the file normally (same schema version) and ignore the
  extra table. If an older build removes or plays a request meanwhile, this build derives the points
  decision from the request's state when it returns, by the same rules. Spindle 0.7.0 is unaffected
  by the table (its downgrade rules are unchanged).
* **Restore.** Restoring a backup made before the table existed removes the ledger; redemptions not
  yet completed then stay open in the Twitch reward queue (nothing is refunded or completed twice,
  because nothing is known to do).
* **Retention.** What finished rows say about the viewer (name, ID, song text, why it was refused) is deleted 30 days
  after they finished, or 5 days for Spotify. While the request itself is still in the history the rest
  of the row stays, so the request is not taken for a chat request; without it the row is deleted. One for a reward Spindle did not create counts from when its request finished.
  A redemption that waits for the streamer's decision stays; its Spotify request goes after 5 days
  all the same (never before Spindle has moved the points on from `awaiting`).
* **Disconnect and delete (Spotify).** In one transaction: the points of every Spotify request still
  waiting on one are decided (`settle_before_delete`: never sent, returned; accepted, completed; the
  rest, the streamer), the typed words and refusal reasons are emptied, the viewer's name and ID too for
  settled rows, and the requests are deleted. IDs stay, so a replayed event is never taken twice. The
  backups are cleaned in the same way, and there every viewer's name goes (`forget_redemption_words`), and the confirmation says how many
  points are returned or left to the streamer (`ChannelPoints.delete_note`).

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
* Dismiss: `points.dismiss(key, shown_version=...)`, offered when `status.dismissable`. Kept apart from
  the decisions: it needs no connection and cannot reach the outbox.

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
  not connected, nothing needs you).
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
| external reward, request refused | Dismiss here | no (changes nothing in Twitch) | `external` -> `left_to_streamer` | off the list; "Dismissed here. Handle the points in Twitch."; a replay of the event does not bring it back |
| external, left to you, or no permission/identity | Open Twitch reward queue | no | none | opens `twitch.tv/popout/<login>/reward-queue` on the click |

The compare-and-set requires, in SQLite, the points state and `version` the interface showed,
`managed=1`, and for Refund/Complete the current broadcaster id and Client ID (or none recorded).
Before it, the engine refuses with a sentence and changes nothing when the identity the interface
showed (`Identity`: broadcaster id, Client ID, chosen reward and whether Spindle made it, the
manage permission, the Twitch connection counter) differs from the current one, or when the choice
is not valid for the row now. Nothing is offered while a write is in flight or unclear
(`*_pending`, `*_sending`), for an external reward (only the Twitch link, and Dismiss here once it was
refused), or while Twitch is not connected with Channel Points on (only Leave and the link). A repeated or replayed
choice is answered "already done" and writes nothing more. The decision is saved on a worker
thread; Twitch is written only by the outbox (`sync_once`), never from the interface. A streamer's
Complete is not evidence of delivery: `song_requests` is never changed by it, and the interface
says so.

### Identity, provider switch and account change

* A dialog shown before the current session is refused (see "The session" above).
* `sync_once` skips (leaves untouched in the outbox) a redemption taken on another Twitch account
  than the connected one; it is sent when that account connects again. Another Client ID still goes
  to manual review (Stage 1).
* Switching the music service changes no ledger row: earlier redemptions stay in the list, keep
  reconciling from their requests by the rules of their own service, and the outbox keeps sending them
  under their own identity while Twitch is connected with Channel Points on. New redemptions go to the
  service in use.
* A 401 on a write marks the manage permission refused until the next connection, so the list shows
  "permission unavailable" instead of choices.

### Remaining gaps

* A redemption still in the client's memory when Spindle leaves chat (or when the line is full), or when
  another reward is chosen, is not recorded; it stays open in Twitch's reward queue.
* With Channel Points switched off, or while Twitch is not connected, Refund and Complete are
  not offered (Spindle could not check the account); those redemptions wait, or the streamer uses
  Twitch's reward queue.
* The reward queue address is Twitch's popout page; it was not opened during development (no
  network). Without a known login the Twitch dashboard opens instead.
* The Studio table rows do not show a points badge yet (`request_label` is the seam).

## Not verified

No call was made to Twitch or Spotify, and no Affiliate or Partner channel was used. Behaviour against the live API (exact error bodies, 429 headers on these
endpoints, a 409 for a subscription that exists, EventSub revocation reasons, `scope` in refresh
responses) is per the documentation only.
