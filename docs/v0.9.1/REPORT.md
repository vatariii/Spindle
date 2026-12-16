# Spindle 0.9.1 candidate: Spotify cover privacy fix (F-01)

Status: **candidate, not published.** Nothing was merged, tagged or released. Publishing waits for the owner's approval.

## Branch and ancestry

| | |
| :-- | :-- |
| Branch | `hotfix/v0.9.1-privacy` |
| Based on | `9d66539` (released `main`, Spindle 0.9.0; unchanged on the remote) |
| Fix commit (packaged) | `7d767e0` |
| Version | `0.9.1` in source; the package's file version is `0.9.1rc1` ("release candidate, not published") |

## The defect, as found in the 0.9.0 source

**Disconnect and delete** emptied `SpotifyCovers`, but other copies of Spotify covers stayed in the window:

- `Thumbs._memory` kept the `spotify:<id>` row covers.
- `ArtworkSession._still` kept the cover behind the Now page and Studio.
- Each `CoverView` kept scaled pixmaps in `_cache`, `_previous` and `_primed`: the hero, Studio, Listen, mini and micro.
- `SpindleWindow.details` kept the last thumbnail bytes and re-applied them when Listen, mini or micro opened, which brought the cover back.
- Late arrivals could also restore a cover:
  - a fetch already on its way when the cache was cleared was stored when it landed, and announced;
  - a queued `details` signal from the monitor still arrived after the clear.

A switch to Apple Music, a new Spotify sign-in and a Client ID change left all of these in place.

## The change (`7d767e0`)

- **`spindle/providers/spotify/covers.py`**
  - Every cache has a generation, unique across the run.
  - `clear()` and `stop()` move to a new one. A fetch queued or in flight under an older generation is discarded when it lands, without calling `on_ready`.
  - `remember(..., generation=)` ignores a URL read before the latest clear.
- **`spindle/providers/spotify/account.py`**: a completed sign-in clears the covers.
- **`spindle/media_monitor.py`**
  - Spotify playback details carry `cover_generation`, read before the playback request.
  - A cover wait from an earlier generation is dropped.
- **`spindle/ui.py`**
  - `_forget_spotify_artwork()` removes:
    - `spotify:` thumbnails;
    - the Spotify still;
    - every `CoverView`'s scaled copies, including the compact windows;
    - Spotify `details`;
    - the Studio inspector thumbnail and Listen's next-up thumbnail, redrawn even while hidden.

    It also empties the account's cover cache when Spotify is not the active provider.
  - The purge runs on a provider switch or reconnect, and on any change of the cover generation: disconnect, a new sign-in, or a Client ID change (a new account).
  - `update_details` drops Spotify details while Spotify is not active or connected, and strips a cover whose generation is stale.
  - `_local_cover` draws Spotify covers only while Spotify is active and connected.
- **`spindle/gui/covers.py`**: `Thumbs.forget_prefix()` and `CoverView.forget_artwork()`.
- **`spindle/gui/artwork.py`**: the still records whose cover it is. `forget_still('spotify')` removes only a Spotify still and resets the palette to neutral.
- Version 0.9.1. The privacy note and the release note were updated.

Apple Music covers, the Apple still, Apple's disk cache and animated covers are untouched.

## Tests

`tests/test_v091_privacy.py` has 17 tests. They use invented images and the offline Spotify simulator, with no network and no Credential Manager. Races are driven with events: a fetch is held open while the cache is cleared, then released.

| Area | What is checked |
| :-- | :-- |
| Cover cache | A fetch across `clear()` is discarded and not announced. A queued fetch from before a clear never runs. `stop()` mid-fetch keeps nothing. Generations are unique across caches. A cover is fetched again after a clear. |
| Sign-in | A new sign-in empties the cache. |
| Window | Covers go from every view and cache on **Disconnect and delete**, on a switch to Apple Music (Apple covers stay), when a switch happens mid-fetch, and on a Client ID change. Reopening mini after disconnect restores nothing. A late playback answer from before the purge is ignored, and so is one stamped before a new sign-in. After a switch back, a cover comes only from a new fetch. |
| Failure paths | Credential Manager refusing deletion is reported, and the covers still go. A failed request deletion changes nothing and says so, and covers stay because you are still signed in. An Apple still is never dropped with Spotify's. |

Against the 0.9.0 code (window purge disabled), the five window tests fail. They pass with the fix.

**Full suite** on `7d767e0`'s source: 1137 passed in 154 s. That is the 1125 baseline plus the first 12 privacy tests; the last 5 were added afterwards and pass on their own (17/17). No CI run has been triggered for this branch yet.

## Candidate package

Built with `tools/build_candidate.py <out> --version 0.9.1rc1` from the clean `7d767e0` worktree. The installed app was not touched.

| Item | Location | Size | SHA-256 |
| :-- | :-- | --: | :-- |
| Build folder | `releases\builds\Spindle-v0.9.1-rc1\` | 203,420,113 bytes, 288 files | |
| `Spindle.exe` | in the build folder | | `7f4412f4cbacbd1d00c22a59835de3209c79800b8392ba84f194ff149a4c58c4` |
| Zip | `releases\v0.9.1-rc1\Spindle-v0.9.1-rc1-Windows-x64.zip` | 78,849,620 bytes | `e2400081760ba030fcd9c3a20887a6845c9e251e7853617d35f6aa397042d619` |

- The zip test passes, and all 288 extracted files are byte-identical to the build folder.
- No tests, tools, simulator or databases are inside. Not code-signed.
- **Startup check:** offscreen, in a new empty profile (`LOCALAPPDATA` pointed at a scratch folder).
  - It ran for 12 s with 87 MB private memory and 449 handles, then was stopped.
  - It created only `Spindle\requests.db` (with its WAL files) and `spindle.lock` in that profile.
  - No Spindle was running at the time, so no single-instance hand-off took place.

## Residual limits

- Spindle drops every reference it owns to Spotify covers. It does not overwrite freed memory: Python and Qt reuse it later. No claim of physical erasure is made.
- After a switch away and back, Spotify requests that were already waiting show a placeholder. Their cover URLs went with the clear; only new lookups and the song playing now fetch covers again.
- A failed-cover entry (`_failed`) is now cleared with the cache but is otherwise unbounded within one generation, so a transient failure, including a 429, keeps that cover blank until the next clear. Bounding it with a TTL is F-14, scheduled for Stage 1, not this hotfix.
- Real-account behaviour was not exercised: no Spotify sign-in, no real covers. The [owner checklist](OWNER_CHECKLIST.md) covers it.
