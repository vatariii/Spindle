# Spindle 0.9.0: report at the approval boundary

Date: **15 December 2026**. Branch `feature/v0.9.0-spotify`, from `main` at `d6eb3dd` (Spindle
0.8.0, tag `v0.8.0`, both rechecked against GitHub before starting).

## Update: implementation (same day)

The owner chose **Option B** in [PLAN.md section 0](PLAN.md#0-the-owners-decision-before-building)
and asked for the full Spotify integration in one pass. It is built on this branch: sign-in with the
streamer's own Spotify app, search, chat requests, queue delivery, playback, switching, Credential
Manager storage, Disconnect and delete, and the interface. Tests, CI and a 150-minute simulated soak
pass. Nothing has run against real Spotify yet; that and approval are the owner's. Results,
decisions and open items: [../release-v0.9.0/QUALIFICATION.md](../release-v0.9.0/QUALIFICATION.md).
The sections below describe the state before building and are kept as written.

## Update: Songify-style direction (same day)

The owner asked to return to the Songify-style direction. Songify v2.1.1 was reviewed as an
architectural reference only ([SONGIFY_REVIEW.md](SONGIFY_REVIEW.md)). The plan now centres on a
**user-owned Spotify app**, the model Spindle already uses for Twitch.

- **Technically viable:** almost all of the original plan carries over.
- **Not settled:** Spotify's documents neither allow nor forbid the model. Policy §III.5 and
  §III.10 still apply to the Twitch use, and Songify still operating is not proof of authorization.
- **Next:** the owner's decision in [PLAN.md section 0](PLAN.md#0-the-owners-decision-before-building)
  comes before any Spotify code is written.

## Authorization status

**No Spotify approval exists.** Nothing was submitted, registered, accepted or sent. Spindle stays
Apple Music only. No Spotify code was added to Spindle, and no version number was changed. There is
no 0.9.0 release and no release claim.

**Exact blocker:** written approval from Spotify of the specific use (Twitch chat requests queued on
the streamer's own Spotify account), its display and its distribution, plus the owner's own facts
for the application. The packet is [APPROVAL.md](APPROVAL.md). The first owner question is whether
Vatari is a registered business (APPROVAL.md section 3, O1). The Business tier requires one.

A second gate applies to this work itself: the owner confirms which AI-use controls the updated
Spotify terms impose (APPROVAL.md section 2). Until then no Spotify documentation, data or
credentials go into an AI tool. For that reason the December facts in APPROVAL.md are recorded
from the owner's worksheet, with official links to check. They were not read from Spotify's
pages in this pass.

## Committed

| Commit | What |
| --- | --- |
| `0663ccc` | [APPROVAL.md](APPROVAL.md): December changes with sources, AI-use gate, owner facts, consolidated application text, outcomes, sanitized scope template |
| `32e36e3` | Fix: request menus act on the request as they showed it |
| `fbfa3d8` | Fix: the copy of Playing Next is kept only while a request is being checked |
| `fa4c42f` | [PLAN.md](PLAN.md): scope by approval outcome, Spotify versus Apple Music, the interface in prose, the implementation outline, the delta plan. The old inquiry draft is marked superseded |
| `5769616` | The upgrade test now expects a finished request's queue copy to be cleared on open |
| `73d1ca7` | CI also runs on this branch |

## The two fixes

**Stale menus (medium).** In 0.8.0, a menu captured only the request number. Its compare-and-set
check read the request's state when the action fired, from the latest redraw. If the delivery
worker placed the request while the menu was open, a stale **Remove** or **Mark played**
succeeded on a request already in Playing Next. Spindle then stopped tracking it and put the next
request ahead of it. Menus, row buttons and the Studio inspector now carry the state they showed,
and the store refuses the action if the request changed. This was listed as a 0.8.0 limitation.

**Playing Next copy (privacy, medium-low).** Before an add, Spindle saves the songs in Playing Next
so it can tell after a restart whether the add went in. That list of other songs was kept for 30
days after the request finished. It is now cleared when the request is confirmed, and at the next
start for any finished request. Backups taken before an upgrade still contain it, as they contain
everything else.

## Validation

| Kind | Result |
| --- | --- |
| New tests | 6, written first and failing on the old code for the reason described: 4 for the menus, 2 for the queue copy |
| Changed tests | 4, each for the new intended behaviour (signal signature, snapshot retention) |
| Full suite, local, Windows | 1063 passed, 1 failed, on `fa4c42f`. The failure was the upgrade test that expected the queue copy to survive. It was updated in `5769616` and passes (55 in its file). The full suite was not rerun afterwards. CI runs it on the branch head |
| CI | **Passed** on `73d1ca7`, run 49683685591: the full suite on Windows. The Windows preview build runs only on `main` and was skipped |
| Live Apple Music | **Not run.** Neither fix was checked on a physical desktop with Apple Music |
| Spotify | **No calls.** No live account, no harness run, no Spotify data in any test |
| Soak | **Not run.** Still deferred by the owner |

No package was built: there is no candidate, so there are no candidate paths or checksums.

## Remaining gaps

From the delta plan (PLAN.md section 5.3), all needed before a Spotify build:

- retention and deletion for Spotify rows and backups;
- a Disconnect that deletes credentials, also offered for Twitch;
- Spindle's own wording for provider errors;
- the attempt lock on the Apple Music path;
- a schema step that older versions refuse cleanly;
- Stats and chat commands that follow the approved display scope;
- `!unrequest` filtering by provider;
- diagnostics free of Spotify content.

Still open for Apple Music: rc2's background retry and the new menus have not been checked live,
and no long soak has run since 0.7.0.

## Recommendation

- **Do not release.** Nothing here is a release candidate.
- **Owner:** answer O1 to O9 in APPROVAL.md privately, verify the December statements against the
  linked pages, and decide whether and how to apply.
- **If Spotify approves:** send the sanitized scope (APPROVAL.md section 6). The single
  implementation pass in PLAN.md section 4 then runs, limited to that scope.
- **If Spotify declines or does not answer:** ship the two fixes as a 0.8.1 Apple Music update
  after a short live Apple Music check, and run the deferred soak before it.
