# Channel Points song requests (Stage 1, B5)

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
  `CREATE ... IF NOT EXISTS` the first time `ChannelPoints` is constructed (only when the streamer
  uses the feature). `song_requests` and `PRAGMA user_version` (schema 2) are not changed, so no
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

* Construct `ChannelPoints(store, engine, settings, on_status)` when `channel_points_enabled`, and pass
  it to `TwitchClient(..., rewards=points)`; for "Allow Channel Points" pass
  `extra_scopes=scope_for(settings.channel_points_reward_managed), ask_extra_scopes=True`.
* Before Clear Pending / Remove: `points.preview_removal(ids)`; after: `points.requests_changed(ids)`.
* Settings: `points.availability().sentence`; `list_rewards(client, broadcaster_id)` to choose a
  reward (shows managed vs read-only); `create_reward(client, broadcaster_id, cost=...)` on a click.
* Requests view: `points.ledger.for_request(id).describe()`; attention list
  `points.ledger.needing_attention()`; decisions `points.streamer_decides(key, 'refund'|'fulfil'|'leave')`.

Wired in Stage 1: the window builds one `ChannelPoints` (`ui.py`), passes it to the Twitch client only
when the streamer turned it on, asks for the extra scope only after the confirmed "Allow on Twitch"
click, previews and reconciles Clear Pending, and Settings has a Channel Points section
(`gui/points_settings.py`: switch, status sentence, reward list, "Create a reward" after a
confirmation, automatic refunds). Not wired yet: the per-request points line and the attention list
with refund / complete / leave decisions in the Requests view; until then such redemptions stay in
the Twitch reward queue for the streamer.

## Not verified

No call was made to Twitch. Behaviour against the live API (exact error bodies, 429 headers on these
endpoints, EventSub revocation reasons, `scope` in refresh responses) is per the documentation only.
