# Spindle v1.0.0 Stage 1: owner checklist

What only the owner can do or decide before Stage 1 is accepted. Nothing here was done on the
owner's behalf: no merge, tag, release, account change, purchase or submission. Branch:
`feature/v1.0.0-stage1` (development preview `1.0.0.dev1`), based on the 0.9.1 privacy hotfix.

## 1. The 0.9.1 privacy hotfix (separate from Stage 1)

- [ ] Review `hotfix/v0.9.1-privacy` (fix 7d767e0, report d00c489) on its own.
- [ ] Decide whether to merge, tag and publish 0.9.1. The candidate zip was built but not published.
- [ ] Run CI on the hotfix branch: GitHub > Actions > "Tests and Windows preview" > Run workflow,
      branch `hotfix/v0.9.1-privacy`. Its pushes do not start CI (the workflow lists only `main` and
      the feature branches), and the hotfix was left unchanged rather than adding a CI commit to it.

## 2. Try the Stage 1 controls on your own PC (a test profile, never your only real one)

Run from the branch with a separate profile. Point `LOCALAPPDATA` at a new folder for that
terminal, so your real requests and settings are not used. Windows Credential Manager is shared by
every profile, and Spindle keeps the Twitch login there per Client ID: use a separate Twitch test
application (its own Client ID), or the login saved for your real one is used.

- [ ] Studio: **Pause requests** refuses new chat requests while waiting ones still go out;
      **Pause sending** keeps taking requests but sends nothing; both read correctly at 1100x700.
- [ ] **Clear N waiting…** lists what it removes; a request that is being sent or was sent stays.
- [ ] Settings > Blocklist: add an artist, a song ("title - artist") and a viewer who has chatted;
      find and unblock them. As a moderator in a test channel, try `!block artist …`, `!block song`
      (no argument: the current song), `!block viewer @name`, `!unblock …`, and the `confirm` step.
- [ ] Settings > Request rules: subscriber / VIP limits, **Only while live**, **Explicit songs**
      (Allow / Refuse marked explicit / Only marked clean). Check the replies in chat.
- [ ] **Only while live** with a test channel: offline refuses viewers' requests with a reason;
      going live opens them without restarting Spindle; your own requests always pass.

## 3. Channel Points (only on a channel you choose to test with)

Channel Points change your channel and viewers' points. Spindle never does either without your
click and a confirmation, and the automated tests never touched Twitch.

- [ ] Decide whether Channel Points requests belong in 1.0.0 at all. They stay off by default.
- [ ] If yes, on a test channel that is Affiliate or Partner: Settings > Channel Points > turn on >
      **Allow on Twitch…** (signs in again with `channel:manage:redemptions`). Check the Twitch
      consent screen names only the chat scopes and that one.
- [ ] **Show my rewards**, then choose one, or **Create a reward…** (adds "Request a song"; confirm
      the cost). Redeem it from a second account and check that:
      the song joins the queue; the redemption is completed only after Apple Music shows the song
      in Playing Next; a refused request (blocked, explicit, not found) returns the points;
      **Clear N waiting…** returns points for paid requests when automatic refunds are on.
- [ ] A reward Spindle did not create stays read only: Spindle takes the request but never
      completes or refunds it. Confirm that is acceptable.
- [ ] Not yet in the interface: a per-request "points" line and the list of redemptions needing
      your decision (refund / complete / leave). Until then those wait in Twitch's own reward queue.
      Decide whether this is needed before 1.0.0.

## 4. Verifications only the owner can do

- [ ] Check the current Twitch API reference for: `stream.online` / `stream.offline` (version 1,
      no scope, cost on a WebSocket session), Get Streams, Custom Rewards and redemption status
      updates, `channel.channel_points_custom_reward_redemption.add`, the eligibility rule (Affiliate
      / Partner), and that `channel:manage:redemptions` covers reading. The B5 implementer read the
      Twitch documentation on 2026-12-16; nothing was verified against the live API.
- [ ] Spotify: current Web API reference and Developer Terms for the matching and explicit-flag
      behaviour (B2/B4). Not verified here; synthetic fixtures only.
- [ ] High-DPI and Windows scaling: screenshots in the evidence ZIP are offscreen renders. Look at
      Studio, Settings (Blocklist, Request rules, Channel Points) at 125 % and 150 % on a real display.
- [ ] F-05 qualification gap: the exact v1.0.0 binary, real Twitch and Apple Music runs, the 4-hour
      soak and cross-PC checks are later gates (Stage 3). Nothing in Stage 1 closes them.

## 5. Decisions made without you (see REPORT.md, "Decisions made without the owner")

- [ ] Read the list in REPORT.md and say which to change.

## 6. Housekeeping

- [ ] The Stage 1 branch was pushed to GitHub for CI only; nothing was merged or tagged.
- [ ] Worktrees used during the work (`Spindle-stage1-a4`, `-a5`, `-b24-catalog`, `-b5-rewards`) are
      merged and can be removed when convenient; their branches were kept.
- [ ] `INQUIRY_DRAFT.md` stays unsent.
