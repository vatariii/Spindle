# Channel Points Modes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a streamer choose chat, Channel Points or both for song requests, with Apple Music and Spotify.

**Architecture:** A small `spindle/request_mode.py` derives the mode from two settings and words it. The command engine enforces it; `channel_points.py` marks its own requests as redeemed and records which service took them. Deletion of Spotify requests settles their points first, inside the same transaction.

**Tech Stack:** Python 3.12, PySide6, SQLite, pytest.

**Spec:** [2026-12-30-channel-points-modes-design.md](../specs/2026-12-30-channel-points-modes-design.md)

## Global Constraints

- No real Twitch, Spotify, Credential Manager or profile in tests; fakes only.
- No automatic duplicate adds; a write whose result is unknown is never sent again.
- No new dependencies. Database schema version unchanged; one column added to `reward_redemptions`.
- Channel Points stay off by default.

## Review Focus

- Points only, but Twitch is disconnected or the reward was deleted: viewers get a true sentence, Settings says requests cannot come in.
- Disconnect and delete while a paid Spotify request waits: the points are returned.
- A Spotify add with an unknown result, then deletion: the streamer decides; nothing is refunded or completed by itself.
- A 1.0.0 database with redemptions: opens, keeps every row, reads them as Apple Music.
- A refusal naming a Spotify song ("X is longer than ..."): gone after Disconnect and delete.

## Tasks

- [ ] **1. The choice.** Create `spindle/request_mode.py`: `CHAT, POINTS, BOTH`; `request_mode(settings) -> str`; `set_request_mode(settings, mode) -> None`; `how_viewers_request(settings) -> str`. Add `Settings.channel_points_only: bool = False`. `CommandEngine.handle(..., redeemed=False)`; `CommandEngine.points_open: Callable[[], bool] | None`. Tests: `tests/test_v110_request_mode.py` (every mode x viewer, moderator, broadcaster, redemption; old profiles; unknown mode).
- [ ] **2. Spotify.** `channel_points.py`: `PLAYERS`, `Redemption.provider`, column migration, `availability`, `_admit`, `_decide(row, auto_refund)` by provider, `prune`, `RedemptionLedger.settle_before_delete(conn, provider, auto_refund)`, `ChannelPoints.delete_provider(provider) -> int`. `queue_store.py`: `delete_provider(provider, before=None)`, `forget_redemption_words(conn, provider)`, `prune_spotify` guard, `compact` on backups. Tests: `tests/test_v110_spotify_points.py`.
- [ ] **3. Words.** `Reply.song`, `Reply.after`; `_reply`; `Said` kept on the Twitch log line; Settings segmented choice; Now, Studio, guide, About, support bundle. Tests alongside, plus the changed Stage 1 and 2 tests.
- [ ] **4. Docs and version.** `CHANNEL_POINTS.md`, `README.md`, `SPOTIFY_PRIVACY_AND_TERMS.md`, `docs/releases/v1.1.0.md`, version 1.1.0, CI branch.
- [ ] **5. Review, full suite in one process, push the branch.** No merge, tag or release.
