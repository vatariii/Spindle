# Policy memo: Spotify and Spindle

Prepared for the owner on 7 December 2026, and rechecked against the live official pages in
Stage 4 on the same date (see "Stage 4 recheck" below). This memo is not legal advice. It reads
Spotify's public developer terms as published, and flags where a written answer from Spotify is needed.

## Stage 4 recheck (retrieved 7 December 2026)

Every page listed under Sources was loaded again. Nothing was sent to Spotify.

- **Client IDs: the July/February discrepancy is resolved.** The February 2026 migration guide
  limited new apps to one Client ID. The 23 July 2026 quota update raised this to **25 Client IDs
  per developer account**, and the current Apps page says 25 apps. The February guide itself now
  carries a note that the limit was raised in July 2026. The newer rule wins. What did not change:
  the Development Mode quota is counted **per developer account**, shared by every Development Mode
  Client ID on it, and going over it returns HTTP 429 with the reason `QUOTA_EXCEEDED`, distinct from
  ordinary rate limiting. Extra Client IDs are not extra quota, and Spindle must never use them to
  spread or get around a limit. No numeric quota is published.
- **Development mode:** the owner needs Premium (the app stops if it lapses); up to five
  authenticated users per app, each added by hand under Users Management; users who are not
  added get 403. Extended quota is open only to organisations (since 15 May 2025: registered
  business, launched service, at least 250k monthly active users, review of up to six weeks).
- **Add to Queue:** scope `user-modify-playback-state`, Premium only, optional `device_id`, and
  204 means only "command received". Execution order is not guaranteed alongside other Player
  calls. Spindle treats 204 as accepted, never as proof of placement or playback.
- **Get Queue:** the reference page lists `user-read-currently-playing` and
  `user-read-playback-state`, while the Scopes page maps it only to `user-read-currently-playing`.
  The harness requests both. The page does not say whether the list is complete or includes
  autoplay items, so Spindle treats a missing item as "not seen", never as "not queued".
- **Rate limits:** a rolling 30-second window, 429 with `Retry-After`, no published numbers.
- **Developer Policy (effective 15 May 2025) and Terms (version 10):** unchanged since Stage 3.
  §III.4, §III.5, §III.6 and §III.10 are flat prohibitions with no stated approval route. The
  Compliance Tips page says an app that controls playback is a streaming app, and §IV.2 bars
  commercial streaming apps. Terms §IX.1 allows a separate written agreement signed by both
  parties; that is the only general route the documents describe.
- **Redirect URIs:** loopback IP literal over HTTP (`http://127.0.0.1:PORT`) is allowed;
  `localhost` is not. The harness already complies.
- **Contact paths:** the organisation-only Partner Application form (linked from the quota-modes
  page) and the Spotify for Developers community forum. No developer support email or contact page
  was found for policy questions. The legal-notice postal address in Terms §X.6 is for formal notices.

The Stage 4 inquiry draft, which replaces the shorter draft below, is in
[../spotify-stage4/INQUIRY_DRAFT.md](../spotify-stage4/INQUIRY_DRAFT.md). It is **not sent**.

## Short answer

- **Technical access is not permission.** The Web API can technically read a listener's queue
  and add songs to it. Being able to do that says nothing about whether a product may do it.
- **Personal listening harness: appears permitted.** The Stage 1 harness is one developer
  controlling their own playback, in development mode, for personal and non-commercial use.
  That matches how Spotify describes development mode.
- **Spindle's Twitch song requests with Spotify: likely not permitted** without Spotify's written
  authorization. Several Developer Policy terms point against it (below). Until Spotify answers
  in writing, nothing from Spotify goes into Spindle's Twitch pipeline, not even behind a hidden setting.
- **Music licensing is a separate question.** Even if Spotify allowed the integration, that
  would not license Spotify music for broadcast on Twitch. Spindle must never suggest that it does.

## What the terms say (paraphrased)

From the Spotify Developer Policy and Developer Terms (version 10, dated 15 May 2025):

| Section | Paraphrase | Bearing on Twitch song requests |
| --- | --- | --- |
| Policy III.4 | No product that includes a non-interactive internet webcasting service (one source to many simultaneous listeners) | A stream carries the music being played |
| Policy III.5 | Do not build a product integrated with streams or content from another service | Twitch chat and streams are another service's content, and requests come from them |
| Policy III.6 | Do not synchronise Spotify content with visual media | A live video stream with music under it |
| Policy III.10 and Terms IV.2 | Personal, non-commercial use only. No commercial use of the platform | Streams are often monetised. Spindle is distributed to other streamers |
| Policy II.4 and IV.2.1 | Attribute Spotify, link back to it, and do not alter artwork | Display rules if any Spotify metadata were ever shown |
| Policy IV.3 | Cache only what is needed, briefly | No long-term storage of Spotify metadata |
| Policy (user data) | Delete personal data when it is no longer needed (within 5 days of a request) | Request history that holds Spotify IDs |

**Development mode.** The app owner needs Premium. Up to five allow-listed users may sign in. The
mode is framed for personal, non-commercial use. An account may hold up to 25 Client IDs (July
2026), but quota is pooled across all of them. Extended quota is open only to organisations that
meet stated requirements. A streamer-facing feature distributed to the public would not fit
development mode.

**Endpoints.** The harness uses only documented endpoints: search, get track, playback state,
available devices, get queue and add to queue. Add to Queue answers "command received". It does
not promise a position, and the API cannot remove or reorder queue items.

## What is unclear

1. Whether III.5 covers a tool where the *streamer* chooses to queue a song, prompted by chat,
   onto their *own* Spotify player. In that case the API is used for the account holder's own
   playback, but the trigger comes from another service.
2. Whether a streamer's personal, unmonetised use would count differently from monetised streams.
3. Whether showing the current song as text on a stream overlay counts as webcasting Spotify content.
4. Whether Spotify Soloist (announced in August 2026) has terms that differ for this case.
5. Whether a bring-your-own-Client-ID model (each streamer registers their own app) would be
   accepted as personal use, or seen as a way around quota modes.
6. Whether a paid, donation-supported or free Spindle changes the answer, since a playback
   controller is a streaming app under the Compliance Tips page.

These are questions for Spotify. Nothing in this branch depends on the answers.

## Proposed question to Spotify (Stage 1 draft, superseded, not sent)

Superseded by the Stage 4 draft linked above, which discloses the commercial model and asks
about display rules, quota and distribution. The owner would send this themselves, either through the Spotify for Developers community forum
or to the legal contact address in section X.6 of the Developer Terms. Nothing has been sent.

> **Subject: Does the Developer Policy allow a streamer to queue chat song requests on their own Spotify player?**
>
> Hello,
>
> I develop Spindle, a free Windows desktop app for Twitch streamers. Today it works only with the
> Apple Music app. Viewers type a song request in Twitch chat. Spindle looks the song up, and the
> streamer's own copy of Apple Music plays it from the streamer's own subscription.
>
> I would like to know whether a Spotify version would be allowed. In that version, a streamer
> would sign in with their own Spotify Premium account. A viewer's chat request would add one
> track to the *streamer's own* playback queue, through the Web API Add Item to Playback Queue
> endpoint. The streamer's stream may carry the audio, as it does with Apple Music today. Spindle
> would not host, record, cache or retransmit any audio. It would show the song title and artist as text.
>
> Having read the Developer Policy, especially sections III.4, III.5, III.6 and III.10, I believe
> this is likely not permitted. I would rather ask than assume. Specifically:
>
> 1. Is this integration permitted under the Developer Policy and Terms, in any form or quota mode?
> 2. If not, is there an approved route, for example a partnership, an agreement or Spotify Soloist?
> 3. If the answer is no, may Spindle keep a private, personal-listening test harness that is never
>    connected to Twitch, in development mode?
>
> I will not release or advertise Spotify support unless I have your written answer.
>
> Thank you.

## What stays mocked

- **Mocked only, with synthetic data:** anything that combines Spotify with Twitch, OBS, chat
  bots, overlays, viewer events or the released app.
- **Live harness:** only the owner's own listening, run by the owner, following the checklist
  in [README.md](README.md). It is never used while streaming or recording.
- **Nothing published:** no Spotify-enabled build is published or advertised, and nothing is
  sent to Spotify automatically.

## Sources

All sources are official Spotify pages, last retrieved 7 December 2026 (Stage 4). Re-check them before relying on this memo.

- Developer Policy: <https://developer.spotify.com/policy>
- Developer Terms: <https://developer.spotify.com/terms>
- Quota modes (development mode, Premium, allow-list): <https://developer.spotify.com/documentation/web-api/concepts/quota-modes>
- Developer access update, Feb 2026: <https://developer.spotify.com/blog/2026-02-06-update-on-developer-access-and-platform-security>
- Web API changes, Feb 2026 (search limit 10, batch lookups removed): <https://developer.spotify.com/documentation/web-api/references/changes/february-2026>
- Quota updates, Jul 2026 (25 Client IDs; quota pooled per developer account; `QUOTA_EXCEEDED`): <https://developer.spotify.com/blog/2026-07-23-web-api-quota-updates>
- Apps (25 apps per developer account): <https://developer.spotify.com/documentation/web-api/concepts/apps>
- February 2026 migration guide (one Client ID, since superseded on that point): <https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide>
- Scopes: <https://developer.spotify.com/documentation/web-api/concepts/scopes>
- Compliance tips: <https://developer.spotify.com/compliance-tips>
- Spotify Soloist, Aug 2026: <https://developer.spotify.com/blog/2026-08-13-introducing-spotify-soloist>
- Authorization Code with PKCE: <https://developer.spotify.com/documentation/web-api/tutorials/code-pkce-flow>
- Redirect URIs (loopback IP, no `localhost`, exact match): <https://developer.spotify.com/documentation/web-api/concepts/redirect_uri>
- Rate limits: <https://developer.spotify.com/documentation/web-api/concepts/rate-limits>
- Add Item to Playback Queue: <https://developer.spotify.com/documentation/web-api/reference/add-to-queue>
- Get the User's Queue: <https://developer.spotify.com/documentation/web-api/reference/get-queue>
- Get Playback State: <https://developer.spotify.com/documentation/web-api/reference/get-information-about-the-users-current-playback>
- Community forum: <https://community.spotify.com/t5/Spotify-for-Developers/bd-p/Spotify_Developer>
