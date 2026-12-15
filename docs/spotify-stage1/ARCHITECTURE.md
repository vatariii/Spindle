# Architecture and Apple Music risk assessment

## Shape

```
spindle/                          the released app (unchanged)
  providers/                      NEW, inert: imported by nothing in the app yet
    contracts.py                  ProviderId, TrackRef, ProviderTrack, Capability, Outcome,
                                  SubmitResult, MusicProvider protocol, CallMeter
    reconcile.py                  what a before/after queue read can and cannot prove
    fake.py                       synthetic provider with invented songs and scripted faults
    apple.py                      Apple Music Track / Delivery -> contracts (pure mapping)

experiments/spotify_personal/     NEW, developer-only, outside the package, never built
  pkce.py  callback.py  auth.py  tokens.py     sign-in and token storage
  transport.py  api.py  errors.py              allow-listed HTTP and the Web API calls
  parse.py  links.py  provider.py              Spotify -> contracts
  session.py  __main__.py  config.py           the text harness
  mock.py                                      pretend Spotify for mock mode and tests
```

Only one dependency points across the boundary: the harness imports `spindle.providers`, and
nothing points back. `tests/test_spotify_harness.py` checks that boundary. The test fails if
`app.py` or any file under `spindle/` imports `experiments`, or contains the word "spotify". It
also starts a fresh interpreter, imports `app` and the provider modules, and confirms that no
harness module is loaded.

## The provider contract

These rules are what Stage 2 builds on:

- **IDs are scoped.** A `TrackRef` is (provider, native id). `submit()` refuses a reference from
  another provider before anything is sent (`ProviderMismatch`). Spotify's provider id is
  defined only inside the harness.
- **Unknown stays unknown.** `Rating` is EXPLICIT, CLEAN or UNKNOWN. Spotify's `explicit: false`
  means "not explicit, or unknown", so it maps to UNKNOWN. A clean-only rule must not treat it as clean.
- **Capabilities, not assumptions.** Apple Music offers PLAY_NEXT. Spotify offers ADD_TO_QUEUE,
  and nothing else that changes the queue. Asking a provider for something it lacks raises `Unsupported`.
- **Honest outcomes.** A submission returns one of:

  | Outcome | Meaning | Safe to send again? |
  | --- | --- | --- |
  | CONFIRMED | the provider itself attributed a queue entry to this submission (Apple Music's own Play Next verification) | no (already there) |
  | ACCEPTED | the service said "command received"; placement and playback unproven | no |
  | UNCERTAIN | it may or may not have landed (timeout, broken connection, 5xx after sending) | no, a person decides |
  | NOT_SENT | it never left the PC | yes |
  | REJECTED | a definite refusal (rate limit, no device, not allowed) | yes, after fixing the cause |
  | UNAVAILABLE | the song cannot be played for this account | no |

- **Reading proves little.** *(Changed in Stage 2: see `docs/spotify-stage2/README.md`, finding A.)*
  `reconcile.observe()` compares queue snapshots taken before and after a submission and returns
  evidence only: MATCHING_CHANGE, ALREADY_PRESENT, ABSENT, NO_VISIBLE_CHANGE or UNKNOWN.
  - A matching song appearing is never treated as proof: someone else may have queued it.
  - `settle()` keeps the outcome exactly as the provider reported it and attaches the observation.
    It never upgrades ACCEPTED or UNCERTAIN to CONFIRMED, and never makes anything safe to resend.
  - Absence counts only when both snapshots are complete. Spotify's never are.

## The harness

- **Sign-in:** Authorization Code with PKCE (S256, an 86-character verifier, and a separate random `state`).
  - It needs no client secret.
  - The listener binds only to 127.0.0.1 on the registered port. It accepts a single GET on the exact path, and only with the expected Host header.
  - It compares `state` in constant time. A mismatched answer is refused, and the listener keeps waiting for the real one.
  - It stops after a valid answer, a 3-minute timeout, or Ctrl+C.
  - It never shares the port, never logs requests, and replies with `no-store`.
- **Scopes:** three. `user-read-playback-state`, `user-read-currently-playing` and `user-modify-playback-state`. No playlist, library or profile access.
- **Tokens:**
  - **Refresh is single-flight.** One lock, checked twice, so concurrent callers share a single refresh.
  - **Rotation:** a rotated refresh token replaces the old one immediately.
  - **Deletion:** the stored refresh token is deleted only when Spotify says it is invalid (`invalid_grant`), never because of a network error.
  - **Storage:** only the refresh token is stored, in Credential Manager. Before storing, the harness checks that the backend really is Credential Manager and that a test value round-trips. If not, it keeps everything in memory.
  - **Redaction:** token, code, verifier and state objects all redact themselves in `repr`.
- **Transport:**
  - **Allowed endpoints:** host, path and method are checked against an allow-list before sending. The list is the token endpoint, search, a single track, playback, devices, and the queue (GET; POST only for Add to Queue).
  - **Connection rules:** HTTPS only. Certificates are verified, redirects are not followed, and environment proxies are ignored.
  - **Limits:** connect timeout 5 s, read timeout 10 s, and answers are capped at 1 MB.
  - **Failure reporting:** every failure says whether the request can have reached Spotify.
- **Retries:**
  - **Reads** are retried up to three times with backoff.
  - **Add to Queue** is sent at most once per confirmed request. A timeout, a broken connection or a 5xx after sending gives UNCERTAIN, and it is never resent. Only a 401 is resent once, because Spotify refused the request before processing it.
- **Rate limits:**
  - **429:** a 429 pauses every call until Retry-After has passed. Calls made during the pause fail locally, without touching the network.
  - **Quota:** `QUOTA_EXCEEDED` is a separate, longer pause. It is never waited out inline and never worked around.
- **Device:** the harness uses the active device. It never wakes, transfers, plays, pauses or skips. "No active device" is reported, with what to do about it.
- **Interface:**
  - Text only. Each result carries "Song information from Spotify." and a link to open it on Spotify. No artwork is shown or altered.
  - Each add asks you to type `yes` first.
  - After an uncertain add, the harness won't take another until you run `check` (which re-reads the queue and never resends) or `forget`.
- **Efficiency:** no background polling. Each command makes the few calls it needs. An add makes at most three: a queue read, the POST, and a queue read. `stats` shows the call meter.

## Apple Music compatibility and risk

**Stage 1 changes nothing in the released app.**
- `git diff main` shows additions only: `spindle/providers/`, `experiments/`, two test files and these docs. No existing file was modified.
- All 639 existing tests still pass, alongside the 102 new ones.
- `tools/build_candidate.py` collects every `spindle` submodule, so `spindle/providers` is included in a build. It is inert there: nothing imports it, it makes no network calls, and it never mentions Spotify.
- A smoke build was made from this branch. Its archive contains the five `spindle.providers` modules and no `experiments` module.

**Risks that Stage 2 must handle** if a second provider is ever wired in:

| Risk | Where | Why it matters | Mitigation |
| --- | --- | --- | --- |
| Track IDs are not scoped | `queue_store.py` `song_requests.track_id` | An Apple ID and a Spotify ID could collide or be mistaken for each other in history, duplicate checks and recovery | Add a `provider` column with default `apple_music`, as a forward-only migration with a backup. Use `TrackRef` everywhere above storage |
| The catalog is Apple-specific | `catalog.py`, `CommandEngine(store, Catalog(), ...)` | Search, link parsing and the clean filter assume Apple's data | Put the engine behind `MusicProvider.search/resolve`. Treat Rating.UNKNOWN as "not clean" under clean-only rules |
| Delivery means Play Next | `native_queue.py`, `auto_queue.py` | Apple places a song next and verifies it. Spotify appends to the end, and its queue view is partial and cannot be edited | Branch per capability. For Spotify, expect ACCEPTED/UNCERTAIN as normal results and stop promising an order |
| Recovery relies on verification | delivery phases `add_in_flight`, `quarantined` | Spotify cannot remove a wrongly queued song, and a read cannot prove absence | Keep UNCERTAIN as a state a person resolves. Never resend automatically |
| Device | — | Spotify needs an active device. Apple Music is the local app | Report "no active device". Never wake or transfer a device |

The Apple adapter (`spindle/providers/apple.py`) shows that the existing types fit the contract
without changing them:
- `Delivery.verified` maps to CONFIRMED.
- `uncertain`, or interference after an attempted add, maps to UNCERTAIN.
- `permanent` maps to UNAVAILABLE.
- Everything else maps to NOT_SENT.
- Apple's artist string is kept whole rather than guessed apart.

## Compared with Songify v2.1.0

Songify was used only as an architectural reference. I read it to understand behaviour, and
none of its code was copied, translated or ported. Songify is GPL-3.0, and the source zip has no commit id.

| Area | Songify 2.1.0 | This harness |
| --- | --- | --- |
| Sign-in | PKCE on 127.0.0.1:4002 via a third-party SDK | PKCE written against Spotify's documentation. Strict listener (path, Host, state), timeout, Ctrl+C cancel, safe handling of a busy port |
| Scopes | 8, including playlist and library | 3 |
| Secrets at rest | tokens and a client secret in plaintext YAML next to the exe | no client secret. Only the refresh token is stored, in Credential Manager, after the store is checked. Otherwise memory only |
| Refresh | no lock. The token is wiped on any startup exception | single-flight. Rotation kept. Deleted only on `invalid_grant` |
| Add to Queue failures | 503 retried 5 times (risks duplicates). A timeout is reported as failed | sent once. Timeout or 5xx gives "unknown, check the queue". Never resent |
| Rate limits | global cooldown and retry loop. Retry-After over 300 s is guessed to be the daily quota | honours Retry-After. Treats `QUOTA_EXCEEDED` as its own pause. Makes no calls while paused |
| Polling | every 2 s by default, on the UI thread, with a duplicate playback read on track change | none. Calls happen only on demand |
| Other data | embed-page scraping, a third-party relay, cloud queue mirroring with viewer names | official Web API endpoints only, on an allow-list. Nothing leaves the PC except calls to Spotify |
| Logging | logs state and response bodies | logs nothing. The meter counts operations only |
| Duplicates | checks only its own list | reads Spotify's queue, and says when a sighting cannot be attributed |

## Sources and dependencies

- **Dependencies:** no new ones. The harness uses `requests` (2.34.2, Apache-2.0) and `keyring`
  (25.7.0, MIT), which `requirements.txt` already lists, plus the Python 3.12 standard library.
  It uses no Spotify SDK.
- **Spotify documentation used:** listed in [POLICY.md](POLICY.md#sources).
- **Songify v2.1.0** (GPL-3.0): architecture reference only. No code, assets or text from it are in this branch.
