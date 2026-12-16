# Spindle 0.9.0: scope, interface and delta plan

**Status update, 15 December 2026 (later):** the owner chose **Option B** (section 0) and asked for
the implementation in one pass. It is built on this branch and waiting for the owner's live checks
and approval. What was done against each item, including the one departure from section 5.3 (no
schema step), is in [../release-v0.9.0/QUALIFICATION.md](../release-v0.9.0/QUALIFICATION.md). The
text below is the plan as written before building.

Status on **15 December 2026**: planning only. Nothing in sections 1 to 4 is built yet. Section 5
lists the provider-neutral fixes already made, which help Apple Music users whatever happens with
Spotify.

**Revised the same day** after the owner asked to return to the Songify-style direction. Spotify
has **not** approved anything ([APPROVAL.md](APPROVAL.md)). Business registration is not the only
route: the plan now centres on a **user-owned Spotify app**, like Spindle's Twitch setup and like
Songify (see [SONGIFY_REVIEW.md](SONGIFY_REVIEW.md)). Section 0 holds the decision only the owner
can make before anything is built.

Baseline: `main` at `d6eb3dd` (Spindle 0.8.0, tag `v0.8.0`). Branch: `feature/v0.9.0-spotify`.

Every example below uses invented data: the viewer `@lanternfish`, the song "Paper Comets" by
Hollow Orchard. None of it comes from Spotify.

## 0. The owner's decision before building

**The route.** Each streamer creates their own Spotify app on the Personal tier, pastes its Client
ID into Spindle, and signs in with PKCE. That makes the streamer the Spotify developer, using their
own app for themselves. Spindle ships no Spotify Client ID and runs no server.

**What is documented** ([SONGIFY_REVIEW.md](SONGIFY_REVIEW.md) section 2):

- Spotify's terms neither allow nor forbid this model.
- The Personal tier covers the app owner plus five users, for a "personal, non-commercial project".
- Songify has used this model since v1.7.0 and updated for the new terms on 8 December 2026,
  without saying anything public about the tiers.

**What is not settled:**

- Whether Spotify counts many per-user apps for one distributed tool as one SDA using many
  Security Codes (Policy §VII.2).
- **Above all**, Policy §III.5 (no products "integrated with streams or any other content from
  another service") and §III.10 (not "broadcast or played publicly"). They apply whoever owns the
  Client ID, and Twitch song requests are the core of the feature.
- Songify still operating proves nothing either way.

**Who carries the risk:** mainly each streamer, whose own developer app Spotify could restrict or
revoke. There is also reputational risk for Spindle, and the GitHub release could be named in a
complaint.

**The owner chooses one** (recorded here when decided). **Decided 15 December 2026: B**, with the
unresolved policy and distribution risks accepted. The AI-tool gate below was not confirmed, so no
Spotify documentation or data went into the tool (see QUALIFICATION.md).

| | Choice | Effect |
| --- | --- | --- |
| A | **Ask first.** Post the forum question (APPROVAL.md 8.4). Build now on the branch, test privately on the owner's own account, and release only after an answer, or after a waiting period the owner sets | Recommended. Building and private testing within the Personal tier need no one's approval |
| B | **Build and release as opt-in**, with plain disclosure that Spotify has not approved Spindle and that each streamer's use is under their own Spotify developer account and terms | The owner's informed acceptance of the §III.5 risk |
| C | **Do not ship Spotify.** Keep the private harness, ship 0.8.1 with the Apple Music fixes | No Spotify risk |

**One more gate for building with Claude:** Developer Terms §IV.4 lets Spotify documentation and
API material go into an AI coding tool only if the provider keeps nothing past the session, does
not train on it and passes nothing on. The owner confirms that the Claude plan and settings in use
meet those three conditions before the Spotify-specific code is written. Otherwise the owner
writes or reviews that part themselves outside the tool. Without that confirmation, only the
provider-neutral parts (engine, storage, deletion, interface states) are built with Claude.

## 1. Scope

0.9.0 is **Spotify as a second music service, using the streamer's own Spotify app**. It is opt-in.
Apple Music stays the default and works exactly as in 0.8.0.

**In:**

- the Spotify Client ID setting and a setup guide;
- sign-in (PKCE) and Disconnect with deletion;
- search and Spotify link lookup;
- the same request rules as Apple Music;
- Add to Queue (append);
- a read-only check of playback and the queue while a request waits;
- in-app states with attribution;
- chat replies and `!song` / `!np` / `!queue` within the display choice in section 3.

**Out:**

- skip, pause, resume, playlists, device transfer;
- overlays, OBS sources, an upload server;
- channel-points rewards and Bits;
- a region proxy;
- any paid tier, ads or donations tied to the Spotify feature (Policy §IV.2);
- a Spindle-owned Client ID.

**Release name:** "Spotify support (bring your own Spotify app)". Never "approved by Spotify",
"official", or a claim that Spotify endorses Spindle.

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
build where the owner has chosen A (after the answer) or B in section 0. An existing installation
keeps Apple Music until the streamer changes it.

**Setting up Spotify.** Settings → Spotify shows a short guide, like the Twitch one:

1. create an app in the Spotify Developer Dashboard, with redirect `http://127.0.0.1:<port>/callback`;
2. tick Web API;
3. paste the Client ID (no secret is ever asked for);
4. Connect.

The guide says plainly that this makes the streamer a Spotify developer under Spotify's Developer
Terms, that Spotify Premium is required, and that Spotify has not approved or endorsed Spindle.

**Choosing a service.** Settings → Music service shows two rows: Apple Music (current) and Spotify.
Choosing Spotify opens a short Lead-in style panel: what Spindle will do (add to the end of your
queue, read what is playing), what it will not do (start, skip or remove songs), and a **Connect
Spotify** button. Switching is refused while a request is being sent or confirmed. Waiting
requests stay with the service they were made for; they are never moved across.

**Connecting.** Connect opens the system browser on Spotify's consent page. Spindle shows "Waiting
for Spotify in your browser" with **Cancel**, and gives up after a few minutes. Success shows the
message "Spotify connected". Spindle reads no profile data, so it shows no account name. Failure says
what happened and offers **Try again**.

**Now.** The header names the service: "Spotify · Desk speakers" (an invented device). With no
active device: "Open Spotify and start playing on any device. Requests wait until then."

**Request states.** Apple Music keeps Waiting, Sending, Confirming, Confirmed. Spotify uses Waiting,
Sending, **Accepted** ("Spotify received it. Spindle can't see where it went yet.") and **In your
queue** when a queue read finds it. An add with no answer shows **Not sure it arrived** with Check
queue, Mark played and Mark resolved. It is never resent automatically.

**Artwork and attribution.** Artwork is shown as delivered, uncropped, with no colour taken
from it (Policy §II.5 asks for metadata and cover art alongside playback): the atmosphere behind the window uses a neutral Spindle palette for Spotify
tracks. Each Spotify item links to its Spotify page and carries the attribution the brand
guidelines require. Spotify content is not shown beside Apple Music content.

**Stats and history.** For Spotify, Stats counts requests and outcomes only (for example "12
requests, 10 accepted, 1 not sure, 1 refused"). It keeps no song titles over time (Terms §IV.3:
no indefinite storage). A finished Spotify request is reduced to its outcome after a short retention
period.

**Disconnect.** Settings → Spotify → **Disconnect and delete**. It stops all Spotify traffic at
once, deletes the sign-in from Credential Manager, deletes Spotify request rows and cached
artwork, and reports what was deleted. If any step fails, it says which and offers Try again.

**Chat.** `!sr` works for Spotify as for Apple Music. Replies containing the title and artist,
and `!song`, `!np` and `!queue`, which post them to chat, follow one setting: **Song names in
chat**. It is on for Apple Music as in 0.8.0. For Spotify the owner picks the default in section
0, because posting Spotify metadata to a public chat is part of the §III.5 / §III.10 question.
With it off, the reply is neutral: "Request #14 received."

## 4. Implementation, one pass, after the owner's decision in section 0

1. **Provider.** A Spotify provider in `spindle/providers/`, behind the existing `MusicProvider`
   contract. It is written for production from the qualified harness logic (sign-in, tokens,
   transport, limits) rather than importing `experiments/`, which stays unpackaged. It uses the
   streamer's own Client ID. Rate limits honour `Retry-After` on every endpoint, with one shared
   pause. Search sends no `market` (the 13 December finding).
2. **Sign-in.** Authorization Code with PKCE (S256), `state`, a verified loopback redirect, a
   timeout and cancellation. Three scopes only: read playback state, read the currently playing
   track, modify playback state (for Add to Queue). The refresh token goes to Credential Manager
   under a Spindle Spotify entry keyed by Client ID, separate from Twitch and from the harness.
   Changing the Client ID deletes the old entry.
   Access tokens stay in memory. One refresh at a time; `invalid_grant` asks the streamer to
   sign in again without looping; network errors and `invalid_client` keep the stored token.
3. **Engine.** The durable request engine, uncertainty quarantine and token-guarded attempts are
   reused unchanged. Requests stay with their original provider. A provider switch is one
   transaction.
4. **Data.** Spotify rows are marked with their provider and reduced to outcome-only records once
   finished, with a short retention period for the song details (proposed: end of session).
   **Disconnect and delete** stops Spotify traffic, deletes the credential and Spotify rows, and
   rewrites or removes backups that contain them, well within the five days of Terms §V.8. It
   verifies the deletion and reports any failure. Restoring an older backup removes Spotify rows
   when the account was disconnected since.
5. **Blockers from the review** (section 5.3): provider error wording, the Apple Music attempt
   lock, a schema step older versions refuse cleanly, Stats per provider, `!unrequest` by
   provider, diagnostics without Spotify content.
6. **Documents.**
   - A privacy notice shown before connecting Spotify (Terms §V.12).
   - An end-user agreement with Spotify's required clauses (§V.11): warranty disclaimers for
     Spotify, no derivative works, no reverse engineering, Spindle responsible for its product,
     Spotify as a third-party beneficiary.
   - README and release notes without any approval or endorsement claim.
   - The owner reviews all three.
7. **Qualification.**
   - One full test run and CI on the exact candidate.
   - One 2 to 4 hour synthetic soak, with no Spotify calls, compared with 0.8.0.
   - An owner-led Apple Music live check, which also covers the stale-menu fix and rc2's retry.
   - An owner-led Spotify check on the owner's own Personal app and account: one or two manual
     requests, Disconnect, and the deletion check.
   - Then the release review. Nothing is published without the owner's approval.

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
