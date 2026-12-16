# Spindle 0.9.0: scope, interface and delta plan

Status on **15 December 2026**: planning only. Spotify has **not** approved anything
([APPROVAL.md](APPROVAL.md)), so nothing in sections 1 to 4 is built. Section 5 lists the
provider-neutral fixes made now, which help Apple Music users whatever Spotify decides.

Baseline: `main` at `d6eb3dd` (Spindle 0.8.0, tag `v0.8.0`). Branch: `feature/v0.9.0-spotify`.

Every example below uses invented data: the viewer `@lanternfish`, the song "Paper Comets" by
Hollow Orchard. None of it comes from Spotify.

## 1. Scope, by approval outcome

The approved scope decides what 0.9.0 is. Nothing is built before the approval exists.

| Approval | 0.9.0 contains | Release name |
| --- | --- | --- |
| None, or declined | Provider-neutral fixes only (section 5) | 0.8.x maintenance. Not "0.9.0 Spotify" |
| Personal tier only | Nothing distributable. The personal harness stays private | No Spotify claim |
| Business, in-app use only, streamer approves each request | Spotify sign-in, search, manual approval, Add to Queue, in-app status. No chat replies with song data, no overlay | "Spotify support (manual approval)" |
| Business, Twitch chat requests approved as described | The full plan below, limited to the written conditions | "Spotify for Twitch song requests", only if those words match the approval |

Never built without explicit written approval of that function: channel-points rewards, overlays,
OBS sources, audio routing, public now-playing, automatic queueing, chat replies that carry
Spotify title, artist or artwork, payments.

## 2. How Spotify differs from Apple Music

The provider contracts already in `spindle/providers/contracts.py` describe these differences. The
interface must say them honestly.

| | Apple Music (0.8.0) | Spotify (planned) |
| --- | --- | --- |
| Where a request goes | Play Next: straight after the current song | Add to Queue: appended, position not promised |
| What "done" means | **Confirmed**: Spindle saw the song in Playing Next | **Accepted**: Spotify received the command. Not proof of placement or playback |
| Seen in the queue | Read-only check of Playing Next | Queue read. A song already queued by autoplay is "in your queue, not confirmed" (as in the 13 December test) |
| Remove, reorder, skip | Not offered | Not offered |
| Uncertain add | Never resent. Quarantined until the streamer settles it | Same rule. An add with no answer is never resent |
| Device | The Apple Music app on this PC | The streamer's own active Spotify device. No device: the request waits and says why |

## 3. Interface (prose only)

The 0.8.0 design stays: the Lead-in serif brand, Now, Studio, Activity, Settings, Stats, Listen,
Mini and Micro, tray focus safety, and the 1100 × 700 minimum window. Spotify appears only in an
approved build. An existing installation keeps Apple Music until the streamer changes it.

**Choosing a service.** Settings → Music service shows two rows: Apple Music (current) and Spotify.
Choosing Spotify opens a short Lead-in style panel: what Spindle will do (add to the end of your
queue, read what is playing), what it will not do (start, skip or remove songs), and a **Connect
Spotify** button. Switching is refused while a request is being sent or confirmed. Waiting
requests stay with the service they were made for; they are never moved across.

**Connecting.** Connect opens the system browser on Spotify's consent page. Spindle shows "Waiting
for Spotify in your browser" with **Cancel**, and gives up after a few minutes. Success shows the
account's display name only if the approval allows it; otherwise "Spotify connected". Failure says
what happened and offers **Try again**.

**Now.** The header names the service: "Spotify · Desk speakers" (an invented device). With no
active device: "Open Spotify and start playing on any device. Requests wait until then."

**Request states.** Apple Music keeps Waiting, Sending, Confirming, Confirmed. Spotify uses Waiting,
Sending, **Accepted** ("Spotify received it. Spindle can't see where it went yet.") and **In your
queue** when a queue read finds it. An add with no answer shows **Not sure it arrived** with Check
queue, Mark played and Mark resolved. It is never resent automatically.

**Artwork and attribution.** If artwork is allowed, it is shown as delivered, uncropped, with no
colour taken from it: the atmosphere behind the window uses a neutral Spindle palette for Spotify
tracks. Each Spotify item links to its Spotify page and carries the attribution the brand
guidelines require. Spotify content is not shown beside Apple Music content.

**Stats and history.** For Spotify, Stats counts requests and outcomes only (for example "12
requests, 10 accepted, 1 not sure, 1 refused"). It keeps no song titles over time unless the
approval allows it. A finished Spotify request is reduced to its outcome after a short retention
period.

**Disconnect.** Settings → Spotify → **Disconnect and delete**. It stops all Spotify traffic at
once, deletes the sign-in from Credential Manager, deletes Spotify request rows and cached
artwork, and reports what was deleted. If any step fails, it says which and offers Try again.

**Chat.** `!sr` keeps working for Spotify only if the approval covers Twitch requests. Replies
that contain the title and artist, and `!song`, `!np` and `!queue`, which post them to chat, are
enabled for Spotify only if the approval allows showing that data to viewers. Otherwise the reply
is neutral: "Request #14 received."

## 4. Implementation outline, after approval only

One pass, limited to the written scope:

1. **Provider.** A Spotify provider behind the existing `MusicProvider` contract, using the
   approved app's single Client ID. The personal harness stays in `experiments/` and is not
   imported. Rate limits honour `Retry-After` on every endpoint, with one shared pause.
2. **Sign-in.** Authorization Code with PKCE (S256), `state`, a verified loopback redirect, a
   timeout and cancellation. Only the approved scopes. The refresh token goes to Credential
   Manager under a Spindle Spotify entry, separate from Twitch and from the personal harness.
   Access tokens stay in memory. One refresh at a time; `invalid_grant` asks the streamer to
   sign in again without looping; network errors and `invalid_client` keep the stored token.
3. **Engine.** The durable request engine, uncertainty quarantine and token-guarded attempts are
   reused unchanged. Requests stay with their original provider. A provider switch is one
   transaction.
4. **Data.** Spotify rows are marked with their provider and pruned to outcome-only records after
   the approved retention period. Backups taken after a disconnect contain no Spotify rows.
   Restoring an older backup removes Spotify rows when the account was disconnected since.
5. **Documents.** Privacy notice and end-user terms, written to Spotify's requirements and
   reviewed by the owner.
6. **Qualification.** One full test run and CI on the exact candidate, one 2 to 4 hour synthetic
   soak with no Spotify calls, an owner-led Apple Music live check, owner-led Spotify checks
   within the written scope, then the release review. Nothing is published without the owner's
   approval.

## 5. Delta plan and provider-neutral work

The baseline was reviewed for persistence, cleanup, credential isolation and provider isolation.
The review read the code only: no network, no real profile, nothing under `experiments/` beyond
its file names.

### 5.1 Fixed now (they help Apple Music users today)

| Fix | Commit | Tests |
| --- | --- | --- |
| **Request menus act on the request as they showed it.** In 0.8.0, Remove, Mark played, Mark resolved and Retry compared against the window's latest redraw. If the worker placed a request while its menu was open, a stale Remove or Mark played succeeded on a request already in Playing Next, and Spindle then put the next request ahead of it. This was the "stale menu" limitation listed for 0.8.0 | `32e36e3` | `tests/test_v090_stale_menus.py` (4), shell and stage 4 tests updated for the new signal |
| **The copy of Playing Next is kept only while it is needed.** Before an add, Spindle saves the songs in Playing Next, to tell after a restart whether the add went in. It was kept for 30 days after the request finished. Now it is cleared when the request is confirmed, and on the next start for any finished request | `fbfa3d8` | `tests/test_v090_queue_snapshot.py` (2), one migration test updated |

### 5.2 What persists today

| Store | Contains | Kept |
| --- | --- | --- |
| `requests.db`, `song_requests` | Title, artist, album, track id, link, viewer id and name, status, delivery evidence, provider | **Rows are never deleted.** Delivery evidence of finished requests is cleared after 30 days (the queue copy now at once) |
| Upgrade and restore backups (`*.pre-v*.bak`, `*.before-restore-*.bak`) | Full copies of the database | Never pruned |
| `settings.json`, `ui.json` | Twitch Client ID, behaviour and appearance settings. No secrets | Overwritten |
| `diagnostics/background-attempt-*.json` | The requested title and artist, the head and tail of Playing Next, Apple Music control names | Newest 60 |
| `diagnostics/apple-music-controls-*.json` | Redacted control tree, written only when the streamer clicks Inspect | Never pruned |
| `MotionCache/stills`, `videos`, `albums` | Cover images, animated covers, album artist and title | Stills 64 MB, videos by budget, albums until Clear cache |
| Credential Manager, `Spindle Twitch` / Client ID | Twitch token | **Never deleted.** Changing the Client ID leaves the old entry |

There is no file log. Activity and the chat log live in memory only.

### 5.3 Before any Spotify code (blockers for the implementation pass)

1. **Retention and deletion.** Spotify rows cannot follow the Apple Music rule of keeping rows for
   ever. They need a provider-scoped retention period, pruning while Spindle runs (not only at
   start), a deletion path on disconnect, and backups that either exclude Spotify rows or are
   rewritten on disconnect. Restoring an older backup must not bring deleted Spotify rows back.
2. **Provider credentials.** A separate Credential Manager entry per provider. A first-class
   Disconnect that deletes it and verifies the deletion. The same should be offered for Twitch
   (today there is no sign-out, and an old token stays when the Client ID changes).
3. **Provider error text.** A web provider's error text goes verbatim into `last_reason` (kept
   for ever) and into status lines. It could carry account or device names. Spotify errors must
   be mapped to Spindle's own words before they are stored.
4. **Attempt lock on the Apple Music path.** Only the append path and the provider switch take the
   attempt lock. A switch can commit between the Apple Music worker choosing a request and
   claiming it, leaving an Apple Music row being checked while another provider is active. This is
   reachable only in the developer preview today, so it was not changed for Apple Music users. It
   must be fixed before a second provider ships.
5. **Store gate and schema.** The packaged store accepts only Apple Music rows, and 0.7.0 would
   misread rows of another provider. A Spotify build needs a schema step that 0.7.0 and 0.8.0
   refuse cleanly, with a backup and restore instructions for that version.
6. **Stats and chat commands.** Stats count "confirmed" for Apple Music only, which is correct but
   must be labelled per provider. `!song`, `!np`, `!queue` and request replies post title and
   artist to chat: for Spotify they follow the approved display scope (section 3).
7. **`!unrequest`** removes the viewer's newest waiting request without checking its provider.
   Harmless while Apple Music is the only provider. It must filter by provider before Spotify.
8. **Diagnostics.** The background-attempt records contain song titles. For Spotify, diagnostics
   must contain no Spotify content, and the Inspect files need a cap.

### 5.4 Smaller items, left for a later Apple Music update

- Clear cache clears animated covers and album records, not the still covers (its label says
  "animated cover cache", so this matches what it promises). Leftover `.tmp` files from an
  interrupted cover download are not removed.
- Quit waits two seconds for the delivery worker. An Apple Music call cut off at quit becomes
  "Confirming" on the next start. This is by design and safe.
- Stats scan the whole table for "All time". Fine at today's sizes.

### 5.5 Not resolved by this pass

- **rc2's background retry is still not checked live.** Only an owner-led Apple Music session can
  close that. It belongs in the next live check, with the stale-menu fix.
- **No long soak** has run since 0.7.0. The owner deferred it to the Spotify pass. If Spotify is
  declined, it should run before the next Apple Music release instead.
