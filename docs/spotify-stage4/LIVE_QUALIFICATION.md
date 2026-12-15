# Stage 4: live Spotify qualification

Date: **13 December 2026**. Branch: `feature/spotify-foundation`, starting at `0190842`.

This is a private, personal test of the experimental harness (`experiments/spotify_personal`)
against the real Spotify Web API. The owner has Spotify Premium and used their own developer app
in development mode. It is not connected to Spindle, Twitch, chat, OBS, overlays, recording or
broadcasting, and it does not authorize any of them (section 7).

**Result: passed, after one harness fix.** Every step of the checklist in
[README.md section 11](README.md#11-private-spotify-checklist) passed. Search failed at first
because of a parameter the harness sent. That was diagnosed, fixed and tested offline, then passed
live with the fixed code (section 3).

This report is sanitized. It contains no track names, track or device IDs, device names, Client ID,
tokens, account email or screenshots, only outcomes, categories and counts.

## 1. Setup

| Check | Result |
| --- | --- |
| Checkout | `feature/spotify-foundation` at `0190842`, clean and equal to `origin` |
| Python | 3.12.10 from the repository's virtual environment; `requests` and `keyring` present |
| Credential store | `keyring` backend is Windows Credential Manager |
| Offline harness tests before the live run | 86 passed |
| Callback port 43827 | Free |
| Client ID | Entered by the owner through a hidden prompt, so it never appeared on screen, in chat or in shell history. Saved to the harness's own config, never printed, never committed |
| Redirect URI | `http://127.0.0.1:43827/callback` |
| Installed Spindle 0.7.0 and its profile | Not used and not modified. The profile's `requests.db` still has the 0.7.0 layout (`user_version` 0) and was last written before this test |

## 2. Checklist results

The harness ran four times. Runs 2 to 4 restarted from the saved sign-in, without a browser.

| # | Step | Result | Evidence (sanitized) |
| --- | --- | --- | --- |
| 1 | `login` | **Pass** | The owner approved in the browser. "Signed in. The sign-in is kept in Windows Credential Manager." |
| 2 | Scopes and store | **Pass** | `report` lists exactly `user-modify-playback-state`, `user-read-currently-playing`, `user-read-playback-state`. Store: Windows Credential Manager. (`status` shows the store, not the scopes; the checklist is corrected) |
| 3a | `devices` | **Pass** | Before playback: "No devices", stated honestly. After the owner started playback: 2 devices, 1 active |
| 3b | `now` | **Pass** | Before playback: nothing playing, no device active. After: the playing track and active device, matching the Spotify app |
| 4 | `find <text>` | **Pass after fix** | At `0190842`: refused (section 3). With the fix: 10 results, the maximum |
| 4b | `find <track link>` | **Pass** | A Spotify track link resolved to exactly that track (fixed code) |
| 5 | `add <n>`, `yes` | **Pass** | Asked for confirmation and sent only after the owner confirmed. Outcome: **accepted** (Spotify acknowledged, not proof of placement). Sent once, never resent |
| 6 | `queue`, `check` | **Pass** | After the add, the chosen track was first in the upcoming queue. The same track was already further down the queue before the add, from Spotify's own autoplay, so `check` said "in your queue, not confirmed" instead of claiming the add. This is the designed ambiguity rule, and nothing was resent |
| 7 | Relaunch, `status` | **Pass** | "a saved sign-in was found but has not been used this run", then the next call used it with no browser step |
| 8 | `refresh` | **Pass** | "Refresh worked: Spotify issued a new access token (valid about 60 min). The refresh token was kept." |
| 9 | `report`, `stats` | **Pass** | Categories and counts only (section 4) |
| 10 | `unlink` | **Pass** | "Signed out and removed the saved sign-in from this PC." `status` says not signed in. A later read was refused locally ("Sign in to Spotify first") without calling Spotify. A direct Credential Manager lookup found no entry |
| 10b | Remove the app at <https://www.spotify.com/account/apps/> | **Done by the owner** | Done by the owner in their browser on 13 December 2026, after `unlink`, and confirmed in chat. The harness cannot see this, so it was not verified from here |

## 3. Finding: search refused because of `market=from_token`

**Symptom.** At `0190842`, `find` failed with the harness's generic 403 text ("Spotify refused this.
Check that your account is added under User Management…"). Devices, playback and sign-in all worked
with the same token, so User Management and Premium were not the cause.

**Evidence.** A scratch wrapper (not committed) printed Spotify's own error body:
`403 {"error": {"status": 403, "message": "Insufficient client scope"}}`. The harness hides this
body by design and shows only its own mapped message.

**Hypothesis and test.** The harness sent `market=from_token` on `/search`. Spotify then needs the
account's country, which the harness's three playback scopes deliberately do not cover. One
variable was changed, in a scratch wrapper: the same search without `market`. It returned 10
results. Spotify's Search reference lists no scopes and does not mention `from_token`. Without
`market`, Spotify applies the signed-in account's own country.

**Fix** (`experiments/spotify_personal/api.py`). `/search` no longer sends `market`. The harness
does **not** ask for an extra scope such as `user-read-private`, so it still reads no account details.

**Tests.**

* The mock Spotify now answers `/search?market=from_token` with the same 403 as the live API.
* `test_search_sends_no_market_that_needs_a_scope_the_harness_does_not_ask_for` is new, and
  `test_search_never_asks_for_more_than_ten` now asserts that no `market` is sent.
* Both fail on the old code and pass on the fix. All 110 Spotify harness tests pass.

**Live check of the fix.** Run 4 used the committed fixed code. Search returned 10 results and a
track-link lookup worked, with no errors.

**Not changed.**

* Track lookup (`/tracks/{id}`) and playback state (`/me/player`) also send `market=from_token`.
  Both answered 200 live, so they were left as they are.
* The generic 403 message stays. Adding Spotify's raw error text to the harness output is left for
  review, because it would show Spotify-controlled text to the user.

## 4. Sanitized `report` output, by run

Each run's `report` covers only that run.

| Run | Purpose | Calls by type | Mean time per call | Errors | Add outcomes | Refresh |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Sign-in, devices, playback, search at `0190842` | devices 2, playback 2, search 1 | devices 336.0 ms, playback 109.5 ms, search 31.0 ms | forbidden 1 (search) | none | yes (1), refresh token replaced 0× |
| 2 | Relaunch from saved sign-in, diagnosis, `refresh` | search 1 | search 359.0 ms | forbidden 1 (search) | none | yes (2), replaced 0× |
| 3 | Search probe without `market`, add, queue check | search 1, add_to_queue 1, queue 4 | search 594.0 ms, add_to_queue 78.0 ms, queue 218.8 ms | none | accepted 1 | yes (1), replaced 0× |
| 4 | Fixed code: search, link lookup, `unlink` | search 1, track 1 | search 782.0 ms, track 78.0 ms | none | none | yes (1), replaced 0× |

Totals: **14 Spotify API calls** (devices 2, playback 2, search 4, track 1, queue 4, add 1).
2 refused, both the search before the fix. 0 rate limits, 0 quota pauses, 0 uncertain adds, 0
resends. Run 3's `stats`: time waiting on Spotify 1.547 s. Every add was confirmed by the owner in
chat before "yes" was typed.

Run 3 used a scratch wrapper that removed `market` from search only. The add and queue code it ran
is unchanged by the fix, so its add and queue results stand for the fixed code.

## 5. What stayed within limits

* One add, made only after the owner chose the track and confirmed it. No repeated adds, search
  loops, load tests, deliberate failures, device wake or transfer, or start, pause or skip.
* The owner started playback in their own Spotify app. The harness never did.
* No token, Client ID, account email or device identifier was printed to chat, written to the
  repository or put in this report. The only thing checked in Credential Manager was whether the
  entry exists.
* The installed Spindle 0.7.0, its profile and its Twitch sign-in were not touched.

## 6. Left on this PC

* `%LOCALAPPDATA%\SpindleExperiments\spotify_personal\config.json` still holds the Client ID and
  redirect URI, so a later private test needs no setup. It is outside the repository and the
  Spindle profile. Delete the folder to remove it.
* No saved sign-in remains (step 10).

## 7. What this does not change

A successful private test **does not authorize** connecting Spotify to Spindle, Twitch, chat,
channel points, OBS, overlays, audio capture or stream visuals. It also does not authorize producing
a Spotify-enabled build. The release gate that needs **written authorization from Spotify**
([README.md section 16](README.md#16-release-gates-and-proposed-decision)) still stands, and the
inquiry ([INQUIRY_DRAFT.md](INQUIRY_DRAFT.md)) is still not sent.
