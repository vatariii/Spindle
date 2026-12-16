# Inquiry to Spotify: draft, NOT SENT

> **Superseded on 15 December 2026** by [`docs/v0.9.0/APPROVAL.md`](../v0.9.0/APPROVAL.md), after Spotify's
> 8 December changes to developer access. Kept for the record. Do not send this version.

Status: **draft only. Nothing has been sent to Spotify.** The owner reviews it, fills in every
`[OWNER: …]` placeholder truthfully, and decides whether and where to send it. Do not send it with a
placeholder left in, and do not soften the commercial-model paragraph to make a yes more likely: an
answer given about a different model would not cover Spindle.

**Where to send it.** No developer support email or contact page for policy questions was found on
developer.spotify.com (checked 7 December 2026). The documented routes are:

- the Spotify for Developers community forum
  (<https://community.spotify.com/t5/Spotify-for-Developers/bd-p/Spotify_Developer>). This route is
  public, so remove anything you would not publish;
- the Partner Application form linked from the quota-modes page. It is meant for registered
  organisations applying for extended quota, so use it only if that describes you;
- for a formal request for a written agreement (Developer Terms §IX.1), the legal-notice address in
  Developer Terms §X.6.

A forum reply from staff or other developers is not written authorization. Only a written answer
from Spotify that covers the functionality and distribution described below would count.

---

**Subject: Written confirmation requested: Twitch chat song requests queued on the streamer's own Spotify Premium player**

Hello,

I develop Spindle, a Windows desktop app for Twitch streamers. Today it works only with the Apple
Music app on the streamer's own PC. I am asking, before building or releasing anything, whether a
Spotify version would be permitted, and if so under what conditions. I have read the Developer
Policy (effective 15 May 2025), the Developer Terms (version 10), the Compliance Tips page and the
Web API quota pages, and I think several sections may prohibit this. I would rather ask than assume.

**Who I am and how Spindle is distributed.**
[OWNER: individual or registered organisation; country.]
[OWNER: describe the commercial model exactly as it is or will be. For example: free download with
no payments of any kind / free with optional donations or tips (say where) / one-time purchase at
<price> / subscription / sponsorship or advertising / any paid tier, licence key or bundle. Also say
whether your own Twitch streams are monetised, if you would use this yourself.]
[OWNER: expected number of streamers, and whether it is distributed publicly (store, website, GitHub).]

**What the Spotify version would do.**

1. The streamer signs in with their own Spotify Premium account through Authorization Code with
   PKCE, using a Client ID [OWNER: registered by me for Spindle / registered by each streamer for
   themselves]. Spindle stores only the refresh token, in Windows Credential Manager on the
   streamer's PC.
2. A viewer types a song request in the streamer's Twitch chat (or redeems a channel-points reward).
   Spindle looks the song up with the Web API search endpoint.
3. If the streamer's rules accept it, Spindle adds one track to the streamer's own playback queue
   with `POST /v1/me/player/queue`. It never starts, pauses, skips, seeks or transfers playback.
   The streamer can review requests, and queue them only after approving them.
4. Spindle reads playback state and the queue (`GET /v1/me/player`, `GET /v1/me/player/queue`) at a
   modest interval while requests are waiting, to tell the streamer whether a request was seen.
   It treats a 204 as "command received" only.
5. Spindle never hosts, records, caches, captures or retransmits audio. The streamer's Spotify app
   plays the music on their own PC. Their Twitch stream may carry that audio, as it does with Apple
   Music today.
6. [OWNER: say whether you want to show the current song in the app only, or also in a stream
   overlay or OBS browser source, and whether artwork would be shown.]

**What I would like you to confirm in writing.**

1. **Functionality.** Is the use above permitted under the Developer Policy and Terms, in particular
   §III.4 (non-interactive webcasting), §III.5 (products integrated with streams or content from
   another service), §III.6 (synchronising recordings with visual media) and §III.10 (personal,
   non-commercial use)? If only some of it is permitted, which parts?
2. **Commercial model.** The Compliance Tips page says an app that controls playback is a streaming
   app, and §IV.2 says streaming apps may not be commercial. Given the model described above, would
   Spindle's Spotify version be permitted? Would it change if Spindle were entirely free, or if the
   streamer's channel is monetised?
3. **Display rules.** May Spindle show the requested or current track's title, artist and artwork to
   the streamer in the app? May it show them to viewers in chat replies or a stream overlay? If so,
   what attribution, Spotify branding and link-back is required, and does the overlay count as
   synchronising with visual media?
4. **Quota and eligibility.** In Development Mode each app allows five users and the quota is shared
   across a developer account's Client IDs. Extended quota is limited to organisations with at least
   250k monthly active users. Is there an approved way for a small tool like this to serve more than
   five streamers? Would a model where each streamer registers their own Client ID and signs in only
   themselves be acceptable, or would you treat it as a way around quota modes? (I will not use
   extra Client IDs to spread traffic or avoid limits.)
5. **Distribution.** May a Spotify-enabled Spindle be distributed publicly under the model above? If
   it needs a separate agreement under Developer Terms §IX.1, who should I contact?

I understand that permission from Spotify would not license any music for broadcast on Twitch;
music rights are a separate matter, and Spindle will not suggest otherwise. I will not release,
advertise or enable Spotify support unless I have your written answer covering the use above.

Thank you,
[OWNER: name and contact details you are willing to share]

---

## Notes for the owner (not part of the message)

- Fill in the commercial model truthfully, including anything planned. If the model changes later,
  the answer may no longer apply and you would need to ask again.
- Do not include your Client ID, tokens, account email, track names, listening history or
  screenshots of your Spotify account.
- If you post on the public forum, assume the text is permanent and indexed.
- Until a written answer arrives, Spotify stays in the separate personal harness only, and
  Spindle's production preview stays synthetic.
