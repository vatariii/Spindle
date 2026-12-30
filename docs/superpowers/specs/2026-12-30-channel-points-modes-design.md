# Channel Points or chat, with Apple Music or Spotify (1.1.0)

Approved by the owner on 30 December 2026. Extends [CHANNEL_POINTS.md](../../CHANNEL_POINTS.md).

## What the streamer and viewers get

1. **One choice in Settings: how viewers request songs.** *Chat only* (`!sr`, free; the default), *Channel Points only*, or *Both*. With *Channel Points only*, a viewer's `!sr` is answered with the name of the reward to redeem. The streamer and moderators can still use `!sr`.
2. **The same reward works with Apple Music and Spotify.** Whichever service takes requests now takes paid ones too.
3. **A clearer answer in chat:** `♫ @viewer requested Song — Artist with Channel Points.` and what happens next.
4. **Points.** Apple Music: completed once the song is confirmed in Playing Next (as in 1.0.0). Spotify: completed once Spotify accepts the add. Both: returned when nothing was added; anything unclear is left to the streamer.

## Approaches

- *A fourth value replacing `channel_points_enabled`*: one setting, but 1.0.0 would read an existing profile wrongly after a downgrade.
- **Chosen: keep `channel_points_enabled` and add `channel_points_only`.** Existing profiles keep their behaviour (off = chat only, on = both). 1.0.0 ignores the new field and reads "points only" as "both".
- *Falling back to free chat requests while Channel Points do not work*: rejected. The streamer chose that songs cost points, so Spindle says they cannot be taken now and Settings says why.

## Rules

- A redemption goes through the same checks as a chat request, but is marked as redeemed, so the points-only rule never refuses it.
- "Take song requests" off (or `!sr off`) closes both ways of requesting. Refused redemptions get their points back.
- A request is sent at most once. An unclear Spotify add is never sent again and never completed or refunded by Spindle.
- A redemption remembers the music service it was taken with, so its sentences and its deletion follow that service.

## Spotify data

A redemption row holds what the viewer typed and why a request was refused, which can name a Spotify song. So for Spotify:

- finished rows are deleted after 5 days, as Spotify requests are (30 days for Apple Music);
- a finished Spotify request is not deleted before Spindle has decided its points or left them to the streamer;
- **Disconnect and delete** first decides the points of every Spotify request (never sent: returned; accepted: completed; unclear: the streamer decides), in the same transaction as the deletion, then removes the typed words, refusal reasons and, for finished rows, the viewer's name and ID. Undecided rows keep the viewer's name so the streamer can settle them. Backups are cleaned the same way;
- log lines that name a song are marked so they go with the rest.

## Not included

Several rewards, a separate price per role, editing the reward from Spindle, region or playback control. Never tried on a real Affiliate or Partner channel: that is needed before 1.1.0 goes out. Spotify's developer policy may not allow linking Spotify to Twitch; the owner has accepted this for chat and points.
