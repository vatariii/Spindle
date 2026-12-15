# Spotify Stage 1: foundation and private harness

Branch `feature/spotify-foundation`. Not released, not advertised, and not wired into the app.

| Document | What it covers |
| --- | --- |
| This page | What was built, how to run the harness, owner setup, live test checklist |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Provider contracts, harness design, Apple Music risk assessment, comparison with Songify |
| [POLICY.md](POLICY.md) | What Spotify's terms allow, what is unclear, and a proposed question to Spotify (not sent) |
| [STAGE2.md](STAGE2.md) | What Stage 2 would take, and what it waits on |

## What was built

1. **`spindle/providers/`**: a small, typed provider contract (track references scoped to a
   provider, ratings that keep "unknown" separate from "clean", capabilities, honest submission
   outcomes), a synthetic fake provider, and a pure-mapping Apple Music adapter. Nothing in the
   released app imports it yet. No behaviour changed, nothing was migrated, and there is no provider selector.
2. **`experiments/spotify_personal/`**: a developer-only, text-only harness for one person's own
   listening. It lives outside the `spindle` package, so the build does not include it. Mock mode is the default.
3. **Tests**: `tests/test_providers.py` (20) and `tests/test_spotify_harness.py` (82), all
   offline. A guard test fails if the released app ever imports the harness or mentions Spotify.

## Running the harness

From the repository root, with the project's virtual environment:

```powershell
python -m experiments.spotify_personal --demo
```

This runs a scripted walkthrough against a pretend Spotify with invented songs. Nothing leaves
the PC. It shows an accepted add, a lost answer reported as unknown (checked by re-reading the
queue, never resent, and cleared only when you run `forget`), an unplayable song refused before
sending, and a quota pause. (Stage 2 changed this: a queue read is evidence, never confirmation.)

```powershell
python -m experiments.spotify_personal
```

This opens the interactive mock. Type `help` to see the commands. Commands that only exist in mock mode:
`fault lost|timeout|connect|503|429|quota|no_device|premium|403` makes the next add fail that
way, and `next` pretends the current song ended.

Nothing runs in the background. Spotify is only called when you type a command, and `stats`
lists those calls by type, without their content.

## Owner setup for live mode (once)

Live mode is for the owner's own listening only. Do not use it while streaming or recording,
and never with Twitch, OBS, bots or overlays.

1. Sign in at <https://developer.spotify.com/dashboard> with the account that has **Premium**.
   Spotify requires the app owner to have Premium in development mode.
2. **Create app**. Any name and description. Under **Redirect URIs** add exactly:

   ```
   http://127.0.0.1:43827/callback
   ```

   Use `127.0.0.1`, not `localhost`: Spotify does not accept `localhost`, and the address must match exactly.
3. Under **Which API/SDKs are you planning to use?**, tick **Web API** only. Save.
4. In **Users Management**, add the Spotify account you will sign in with, if it is not the
   owner's own account. Development mode allows up to five people per app. Use an app made only
   for this harness: an account may hold up to 25 Client IDs, but they all share one Development
   Mode quota, so a second app adds no capacity and must not be used to spread calls.
5. Copy the **Client ID**. Do not copy the client secret. The harness uses PKCE and never asks for
   the secret. Save the Client ID locally:

   ```powershell
   python -m experiments.spotify_personal --set-client-id <your-client-id>
   ```

   It is written to `%LOCALAPPDATA%\SpindleExperiments\spotify_personal\config.json`, outside the
   repository and away from Spindle's own settings. Alternatively, set `SPINDLE_SPOTIFY_CLIENT_ID`.
6. Start live mode and type `personal` when asked to confirm personal use:

   ```powershell
   python -m experiments.spotify_personal --live
   ```

If port 43827 is busy, the harness says so and does not pick another port. A different port
would not match the registered redirect URI. Close whatever is using the port, or change both
the registered URI and `port` in `config.json`.

### What live mode stores

- Only the **refresh token** is kept between runs, in **Windows Credential Manager** under
  "Spindle Spotify harness (experimental)". That entry is separate from Spindle's Twitch entry.
  If Credential Manager cannot be confirmed, nothing is stored, and you sign in again next time.
- The access token stays in memory for its hour. Tokens, codes, the verifier and the callback
  query are never printed or logged.
- `unlink` forgets the sign-in on this PC. To revoke the app completely, remove it at
  <https://www.spotify.com/account/apps/>.

## Live test checklist (pending: not yet run)

No live Spotify call has been made. All results so far are mock results. When the owner runs
the test, record each step as pass or fail:

1. `login`: the browser opens Spotify's consent page, which lists three permissions (playback
   state, currently playing, control playback). Approve it. The harness reports "Signed in. The
   sign-in is kept in Windows Credential Manager."
2. `devices`, then `now`: these match what the Spotify app shows. Playback must already be running.
3. `find <a song you like>`, then `add 1`, then type `yes`: the song appears in Spotify's queue.
   The harness says "Accepted" (Spotify's answer is not proof of placement), plus what the queue showed.
4. `queue`, then `check`, then `stats`: the call counts look small and sensible.
5. Quit and start `--live` again. `status` says a saved sign-in was found but not yet used this
   run. `refresh` proves it with one token call, with no browser step.
6. `report` prints the sanitized summary (categories and counts only).
7. `unlink`, then remove the app at spotify.com/account/apps.

The current, sanitized version of this checklist is in
[../spotify-stage4/README.md](../spotify-stage4/README.md#private-spotify-checklist).

Things to watch for: the harness must never start, pause or skip playback, or switch devices.
