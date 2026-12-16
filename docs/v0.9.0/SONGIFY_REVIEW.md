# Songify as an architectural reference (v2.1.1)

Reviewed on **15 December 2026**. Songify (<https://github.com/songify-rocks/Songify>) is GPL-3.0.
Spindle uses it **as an architectural reference only**. No Songify code was copied, translated or
paraphrased into Spindle. This review read Songify's release notes, wiki, commit messages and file
names, and checked three facts in its source: the auth flow, the redirect address and which
playback calls exist. Spindle is not licensed under the GPL and must stay independent of Songify's
code.

Each statement is marked **[D]** (documented by Songify or Spotify, with source) or **[A]**
(assumption or interpretation).

## 1. What Songify does

**Release.** v2.1.1, 8 December 2026: "the first step in getting Songify ready" for Spotify's new
terms. "More changes will follow." [D: release notes]

**User-owned Spotify app.** Since v1.7.0, each user creates their own Spotify developer app and
enters its Client ID. [D: Spotify setup wiki; issue #143] The maintainer's stated reason (April
2025) was rate limits on the shared app: about 7 million requests a day, failing "even with an
extended quota". [D: issue #143] It was a reliability decision, not a policy one.

**Sign-in.** Authorization Code with PKCE (S256). Only the Client ID is used, with no secret, and
the loopback redirect is `http://127.0.0.1:4002/auth`. [D: source file `SpotifyPkceAuthService.cs`
and the setup wiki]

**Song requests.** These come from chat commands and channel-point rewards. Songify applies
per-level limits, cooldowns, blocklists and refunds. Songify uses Add to Queue, and also skip,
pause and resume. [D: wiki; call names in `SpotifyApiHandler.cs`] Removing a request in Songify
"does not always remove the same item from Spotify's own queue". [D: wiki]

**Polling.** Now-playing is read every 2 s by default, including while the channel is offline.
An optional "live gate" polls only while live. [D: wiki]

**Changes for the new terms (v2.1.1, commit "prepare for the new Spotify Developer Terms").** [D]

- Tokens, the client secret and the proxy password are encrypted on disk with Windows DPAPI.
- A Disconnect button deletes the saved login, profile and playlists, also from Songify's own
  backups. Deleting local song history is optional.
- Token refreshes that finish after a disconnect are ignored.
- An "Upload song info" switch can stop uploads to Songify's server. It stays on by default
  because the overlay widgets need it.
- A Spotify icon links to each Spotify track in the Home and Queue pages.
- Account data was removed from the WebSocket feed.
- Playlist details are read only from the Web API and oEmbed. A file that read Spotify's embed
  page was removed.

**Not addressed.** Songify has **made no public statement** on the Personal, Business and Partner
tiers, the five-user limit, or whether user-owned apps remain allowed. No issue, release note or
wiki page found mentions them. [D: searched releases, wiki and issues on 15 December 2026]

**Commercial and server side.** Songify Premium is a paid subscription, sold through Stripe since
2.0.8 ("the core app stays free"). It adds cloud sync and premium widget styles. Songify also
uploads the current song and queue to its own server for stream widgets, and offers a proxy for
when Spotify says it is "unavailable in your country". [D: release notes 2.0.8 and 2.1.1; Premium
wiki]

## 2. Is the user-owned app model permitted?

**What Spotify's documents say** (Developer Terms, updated 8 December 2026; Developer Policy,
effective 7 January 2027): [D]

- No clause allows or forbids an app whose users register their own developer app.
- "You must use a separate Security Code for each SDA. You may not use more than one Security Code
  for each SDA" (Policy §VII.2).
- No sharing of credentials or Security Codes (Terms §VI.1.3).
- The licence is "for private personal use by you or your end users" (Terms §III.1.1).
- The Personal tier is for a "personal, non-commercial project": the owner plus up to five users,
  and the owner needs Premium.
- There is no explicit anti-circumvention clause. Extra quota may be used only for the approved
  use case (§VI.7.3).

**Interpretation.** [A]

- Under a user-owned model, each streamer becomes a Spotify developer in their own right, with
  their own Personal-tier app, used by themselves. That fits the Personal tier's numbers (one
  user) and "private personal use".
- Whether Spotify treats a widely distributed tool with many per-user apps as **one SDA using many
  Security Codes** (§VII.2) is **not settled by any document**. It can be read either way.
- Spindle's reason would be honest: no shared app is available to an unregistered individual. It
  would not be about multiplying quota. Spotify may still see it differently.

**What the model does not change.** [D for the text, A for its application] Policy §III.5 ("no
products integrated with streams or any other content from another service") and §III.10
("personal, non-commercial use", not "broadcast or played publicly") apply whoever owns the Client
ID. Under a user-owned model the streamer, as the developer, is the one bound by them. Spindle is
the tool that makes the integration.

**Songify's continued operation is not proof of authorization.** [A] It may reflect enforcement
priorities, timing (the new terms take effect on 7 January 2027 for existing developers), or a
private arrangement nobody has disclosed. Its paid Premium tier, server uploads and region proxy
also make its position different from Spindle's.

## 3. Compared with Spindle

| Area | Songify 2.1.1 | Spindle today | Viable for 0.9.0? |
| --- | --- | --- | --- |
| Client ID model | User-owned Spotify app | Twitch is already user-owned (Public Client, Client ID only). The Spotify harness used the owner's own app | **Yes**: the same pattern as Twitch |
| Sign-in | PKCE S256, loopback 127.0.0.1:4002, no secret | Harness: PKCE S256, loopback 127.0.0.1:43827, `state`, timeout, no secret. Live-tested 13 December | **Yes**, as is |
| Token storage | DPAPI-encrypted config file | Harness: Windows Credential Manager (`keyring`) | **Yes**. Credential Manager is at least as strong; keep it |
| Disconnect | Deletes login, profile, playlists, backups; history optional | Harness `unlink` deletes the credential. Spindle has no Spotify data yet | Needs the deletion design (PLAN 5.3), 5-day limit (Terms §V.8) |
| Add to queue | Add to Queue | Provider contract `ADD_TO_QUEUE` = append, "accepted" not "confirmed"; tested live once | **Yes** |
| Playback control | Skip, pause, resume | None, by design | Keep none |
| Polling | Every 2 s, optional live gate | Reads only while a request waits, with shared rate-limit pause | **Yes**, and lighter than Songify |
| Request engine | Queue window, refunds, cooldowns | Durable store, uncertainty quarantine, no blind resend, cross-process admission | **Yes**, stronger |
| Server and overlays | Uploads song and queue to its server; widgets | Local-only, no server | Keep local-only |
| Region proxy | Yes | No | Do not add |
| Paid tier | Songify Premium | Free | Stay free (Policy §IV.2) |
| Attribution | Spotify icon and track link | Contract has `url` for attribution | Add, following Spotify's design guidelines |

**What carries over from the original plan.** Technically, almost everything. The provider
contracts, runtime and durable engine are already in `spindle/`. The harness's sign-in, token,
transport and rate-limit logic (about 1,100 lines in `experiments/spotify_personal`, excluding its
CLI and mock) was qualified live and can be rewritten into a production provider. Two things change:

- the Client ID comes from the streamer, as Twitch's already does;
- the approval packet's single-app assumption drops out.

**What Songify shows that Spindle should also do** (ideas only, implemented independently):

- Disconnect also cleans backups.
- Stale refreshes after a disconnect are dropped.
- Each Spotify item carries a visible attribution link.
- Nothing is read from Spotify's web pages; only the Web API is used.

## 4. Sources (15 December 2026)

- Releases: <https://github.com/songify-rocks/Songify/releases> (v2.1.1, v2.1.0, v2.0.8, v2.0.7, v2.0.6, v2.0.5)
- Wiki: <https://github.com/songify-rocks/Songify/wiki/Spotify-setup>,
  <https://github.com/songify-rocks/Songify/wiki/Song-requests>,
  <https://github.com/songify-rocks/Songify/wiki/Songify-Premium>,
  `docs/wiki/Spotify-fetching-Test-Mode-and-live-gating.md` in the repository
- Commit "feat(spotify): prepare for the new Spotify Developer Terms" (8 December 2026)
- Issue #143: <https://github.com/songify-rocks/Songify/issues/143>
- Songify FAQ: <https://songify.rocks/faq/setting-up-spotify-integration>
- Spotify: <https://developer.spotify.com/terms>, <https://developer.spotify.com/policy>,
  <https://developer.spotify.com/business/documentation/web-api/concepts/access-tiers>
