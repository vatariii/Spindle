# Stage 3 report

Stage 3 is the last round of corrections before Spindle 1.0.0 is offered for release. It answers the
round 2 audit, builds the package and the installer, and prepares the owner's own checks.

- Base: `1f721c2edd838f3e8b7853d54c86336f7308783a`, the accepted Stage 2.
- Branch: `feature/v1.0.0-stage3`. This report describes the source of `4b631a3`. Commits after it
  add the licence, change the credit line in About (`spindle/gui/dialogs.py`) and one test for it, and
  change documents and pictures. Nothing else in `app.py`, `spindle/` or the tests is different.
- Version in the source: `1.0.0`.

**What this document cannot say.** A file in the source cannot name the commit that contains it, or
the hash of a package built from it. It also cannot report a run that happened after it was written.
So the frozen commit, the package hashes, the test counts, the CI links, the migration run and the
four-hour run are in the evidence package, outside the source. Where this report names a test, it
says that the test exists and what it covers. The evidence package says whether it passed on the
frozen commit.

**Kinds of evidence.** They are not interchangeable, and this report names them:

| Word used here | Meaning |
| :-- | :-- |
| offscreen | the real windows, drawn by Qt without a display, on a development PC |
| with fakes | the real code, with Twitch, Spotify or Apple Music replaced by stand-ins |
| packaged | the built `Spindle.exe`, started on a development PC with an invented profile |
| CI | GitHub's Windows machine |
| owner live | the owner's PCs, accounts and eyes. None of it has been done for Stage 3 yet |

## What changed

### A1. A song is credited to the right request (D-05)

- **Cause.** The playing song was matched to a request by title and artist only. The same song
  requested through the other service, or under an earlier Spotify sign-in, could lend its viewer
  name, its cover or its export line to the wrong song.
- **Fix.** One shared rule decides. Provider and Spotify sign-in must agree. When both sides have an
  ID, the IDs decide. Otherwise the title and artist must be exactly the same. A saved row with no
  provider field is an old Apple Music row. A row with an empty provider matches nothing. The text
  export takes credit from Apple Music requests only.
- **Code.** `is_request_for` and `attribution` in `spindle/gui/data.py`; `update_track`,
  `current_song_link` and `_show_credit` in `spindle/ui.py`; `Track.sign_in` in `spindle/models.py`.
- **Tests.** `tests/test_v100_identity.py`.

### A2. A cover never outlives its sign-in (D-03)

- **Cause.** The CI failure was in the test: the running reader had fetched the new sign-in's cover,
  which is correct, and the test took it for the old one. Looking for the reported leak found other
  faults. A fetch left over from before a clear held up the next sign-in's cover. The earlier
  account's song stayed on screen until the first read of the new one. A cover on its way could
  still be drawn after a deletion or a close. A hidden Listen window kept the pixels. Going to
  Spotify and back lost the Apple Music cover.
- **Fix.** Covers carry a generation number that every clear raises, checked when a cover is stored,
  handed out and drawn. A new sign-in blanks what the last one showed.
- **Code.** `SpotifyCovers` in `spindle/providers/spotify/covers.py`; `ArtworkSession` in
  `spindle/gui/artwork.py`; `_apple_cover` in `spindle/media_monitor.py`; `_forget_spotify_artwork`,
  `_left_behind` and `_follow_sign_in` in `spindle/ui.py`.
- **Limit.** Spindle drops its references and caches. It does not claim to wipe memory.

### A3. Channel Points follow the Twitch session (D-06, D-13)

- **Cause.** The permission to refund or complete a redemption was not tied to the life of the
  Twitch connection. A lost, revoked or replaced session could leave buttons, a reward list or a
  waiting decision that belonged to the earlier one.
- **Fix.** One Twitch client owns one numbered session. When it ends, the session's rights end with
  it. A decision is saved first and sent once, after checks before each request. A result that is
  not known is read from Twitch before anything is sent again. A rate limit holds every redemption,
  not only the first.
- **Also.** One leading `!sr`, `!request` or `!songrequest` in a redemption is taken as a prefix,
  not as part of the song. A refused redemption of a reward made outside Spindle can be put away
  with **Dismiss here**. That changes nothing on Twitch.
- **Code.** `session_started`, `session_ended`, `streamer_decides`, `decide` and `dismiss` in
  `spindle/channel_points.py`; `request_words` in `spindle/commands.py`; `spindle/twitch.py`.
- **Limit.** Everything here ran with fakes. A request that has already passed the last check cannot
  be called back. The rate-limit wait is kept in memory only. How the real Twitch answers a
  subscription that exists, a list or a removal is known from its documentation only.

### A4. Files are saved whole or not at all (D-14)

- **Cause.** A support bundle failed at the first refusal when another program held the file for a
  moment. Its export section passed on whatever was in the settings. The export folder was checked
  before a write but not again at the moment of the swap.
- **Fix.** Five tries with waits of 0.1, 0.2, 0.4 and 0.8 seconds, off the interface thread. Four
  export switches, each true or false, and nothing else. A folder or file swapped for a link is
  refused at the last moment. A cloud folder is named, and a plain folder is suggested.
- **Found on the way.** On Windows, Python's own temporary-file function keeps trying for a very
  long time in a folder that refuses new files. Spindle now uses its own, in the support bundle, the
  export and the settings.
- **Code.** `_put_in_place` in `spindle/support_bundle.py`; `folder_problem`, `_check_folder` and
  `_check_target` in `spindle/local_export.py`; `create_temp` in `spindle/temp_files.py`;
  `write_atomically` in `spindle/settings.py`.

### A5. A busy chat no longer slows the window, and a closed window is freed (D-02, D-15)

- **Cause of the slowness.** Mostly the same work done again on the interface thread: layout,
  converting rows that had not changed, and drawing pages nobody could see.
- **Fix.** Rows are converted again only when they change. History is read once for a redraw. Now is
  not drawn while it is out of sight, and is drawn once, with current content, when it returns. The
  blocklist has an index that gives the same answers as the old matcher.
- **Cause of the memory kept by closed windows.** Several things still pointed at them: a Qt class
  made again for every window, the tray menu, the compact windows, listener lists, and a background
  thread that never ended.
- **Fix.** One `SpindleWindow.shutdown()` that can be called twice, in a fixed order. The database
  is closed only when the last worker is done.
- **Code.** `spindle/policy.py` (`_Index`); `set_requests` and `draw_unseen` in
  `spindle/gui/now.py`; `shutdown`, `_stop_everything` and `_detach` in `spindle/ui.py`;
  `QueueStore.close`; `shutdown` in `spindle/uia2/bridge.py`.
- **Tests.** `tests/test_v100_blocklist_index.py`, `tests/test_v100_responsive.py`,
  `tests/test_v100_teardown.py`.

### B. Interface (D-04, D-07, D-09 to D-12, D-16 to D-18)

- **Contrast themes.** Spindle now uses the system colours in the pairs Windows defines, and follows
  a change while it runs. The normal theme is unchanged. Checked offscreen with colours set by the
  tests, never with a real Windows contrast theme.
- **Captures at 2x.** The capture tool drew a 2x picture at half its size. Fixed, with a check that
  a 2x run holds every page. These are simulated scales, not a physical display.
- **Activity.** The filter keeps its height whatever the list holds. The owner's own decisions are
  labelled as such.
- **Studio.** Titles are shortened with an ellipsis and can be read whole. The status strip stays.
  At 1100x700 the progress bar gives way.
- **Now and the setup guide.** A sending pause is said once, apart from intake. Long artist names
  take two lines. The guide scrolls with the keyboard alone.
- **Role limits.** The help now says that Channel Points redemptions follow everyone's limits,
  because a redemption carries no badges.

### C. Package, installer and update check (D-08)

- **One entry point.** `tools/build_candidate.py` builds from a clean export of one commit, with
  exact library versions, inspects the result, and writes a manifest and checksums.
- **What the inspection found.** 44 library files from other programs on the build PC had been
  picked up through the search path. They are now refused. Test modules of a dependency, present in
  the 0.9.0 package, are left out.
- **Installer.** For one Windows user, without administrator rights. It never touches the profile.
- **Update check.** It can be turned off. Nothing is asked before its notice has been on screen, and
  the first question comes only at a later start. It only shows a link. It downloads nothing.
- **Start-up.** The player watcher now starts 150 ms after the window is up, because it competed
  with the first picture (`_monitor_start` in `spindle/ui.py`).
- **Runbook.** [BUILD_AND_ROLLBACK.md](BUILD_AND_ROLLBACK.md).

### Found after the area work

- A song blocked by its ID alone is still blocked after a restart (`6169155`).
- A search that fails after a change of service no longer pauses the new service (`cfd002d`).
- A finished request shows when it finished, and small players say why a waiting request is not next
  (`71ddc01`).
- Closing Spindle with Listen open no longer calls back into the window that is going (`a85c3a9`).

### Found by a review of the whole Stage 3 change

After the area work, separate readers went through the whole difference from Stage 2. A second reader
confirmed 27 findings and some smaller ones. The fixes have tests that fail
without them, except a few tooltips that were changed by reading only, and Setup, which only CI can
try. A further reader then attacked the fixes and found more, which are fixed too.

- **A Spotify add could go out twice.** A secure connection that broke while the answer was awaited
  was reported as "never sent", so the song was sent again. The fault is older than Stage 3. Now only
  a refused certificate, before any answer, counts as never sent. Anything else is uncertain and is
  only looked for. `spindle/providers/spotify/transport.py`, `tests/test_v100_unsent.py`.
- **A look at Playing Next that could not be made said nothing was there.** It is now uncertain, and
  the request stays. `spindle/uia2/bridge.py`.
- **Channel Points said ready without a subscription.** A reward chosen, created or changed while
  connected was never subscribed until the next connection. Now the subscription follows the choice,
  Settings say ready only when Twitch confirmed it, and a busy Twitch is asked again after the wait
  it named. A refusal no longer lasts for the rest of the run. `spindle/twitch.py`,
  `spindle/channel_points.py`, `tests/test_v100_points_subscription.py`.
- **Paid requests met "Only while live" too early.** Recorded redemptions were taken before Spindle
  knew whether the stream was live, and were refused. They now wait for the answer, in the order they
  came. If Twitch keeps not saying, they are refused and Spindle's own reward returns the points.
- **Export files with viewer names could stay behind.** One file held by another program stopped the
  others, and a folder that could not be cleaned was forgotten. Every file is tried, and Settings
  keeps naming a folder with leftovers until it is clean or Spindle closes. `spindle/local_export.py`,
  `tests/test_v100_export_leftovers.py`.
- **A second start while the first Spindle was still closing ended without a word.** It now waits up
  to 8 seconds, then opens or says why not. A sign-in to Twitch ends at once when Spindle closes.
- **Pictures and words that stayed.** Studio's inspector kept a Spotify cover after a change of
  service and a request that had been deleted. The minutes since chat connected went on after
  leaving. Tooltips read tags in a song's or viewer's name as formatting. The support window took the
  focus back after a save. `tests/test_v100_screen_findings.py`.
- **Labels with a fixed name.** A screen reader heard "Channel Points status" and not the status. One
  test now checks every label of the window. No screen reader was used.
- **The checks themselves.** The long run measured with a clock that steps by 15.6 ms and lost its
  results in a crash. The package check overlooked error windows. The upgrade check looked less
  closely at the third start. Each result now names its commit. `tests/test_v100_tools.py`.
- **Setup.** The list of installed files is written last, so an interrupted upgrade can still remove
  the older version's files.

### Found by the trial run and after it

A trial of the long run missed three limits, and a test process crashed. Each fix has tests that fail
without it.

- **Spindle could crash when a dialog closed.** Python's garbage collector could start on a worker thread
  while Qt was deleting the dialog, and PySide 6.12 is not safe then. It is rare: about 95,000 dialogs
  closed with normal settings without a crash, but Spindle's own dialogs crashed 2 times of 2 with a
  worker that collected all the time. The collector now runs on the interface thread only, between two
  events. `spindle/gui/collector.py`, `tests/test_v100_collector_app.py`. The test process most likely
  crashed for a related reason, in the tests' own clean-up. That crash never came back unforced, so this
  is not proven. `tests/test_v100_collector.py`.
- **"Disconnect and delete" left Spotify titles in memory.** The Activity list, Studio, replies, the
  answer under the request box, the tray menu and Stats could still show them until Spindle closed. They
  now go at once, and a late message cannot bring one back. Songs that were blocked while Spotify was in
  use stay in the blocklist, with title and artist. `tests/test_v100_deleted_words.py`.
- **A change of service redrew everything twice**, and panels were built in the same moment. There is one
  redraw now, and the panels are built ahead, one at a time. `tests/test_v100_trial_switch.py`.
- **Every Spotify song started a fade between two equal backgrounds.** It no longer does, and hidden
  players let go of their background pictures. `tests/test_v100_trial_paint.py`.
- **Settings kept 65 copies of the whole style sheet.** Each part now gets only the rules it can use, which
  saves about 8 MB. `spindle/gui/part_styles.py`, `tests/test_v100_part_styles.py`.
- **Memory was still over the limit.** Style sheets are written shorter, because Qt keeps every word of
  them. A new background no longer exists beside the old one, a page fade no longer leaves a picture of
  the page behind for each step, a blocklist save no longer builds the whole file in memory, and a library
  that guesses text encodings is not loaded. An answer that names no encoding is now read as UTF-8.
  `tests/test_v100_trial_memory.py`.
- **A Spotify call could slip into a wait.** Spindle looked at the wait, then fetched its sign-in token,
  then sent. If another call was told to wait in between, this one still went out. One long run of about
  90 counted such a call. Spindle now looks again right before it sends. `tests/test_v100_pause_gap.py`.

Left as they are: a Spindle whose window is frozen still counts as answering a second start, and
**Remove files** pressed twice while export runs also removes the live files, which come back at the
next change.

### Found by the first four-hour run

An earlier candidate, `3aa1f96`, passed every other check and then ran for four hours. Nothing was
sent twice, refunded twice or raised an error, but four limits were missed (the figures are under
Measurements). It was withdrawn. Each cause below was reproduced, and each fix has tests that fail
without it.

- **Both windows held two backgrounds during a cover change.** A finished background is now kept in
  24 bits a pixel instead of 32. The pictures are the same, pixel for pixel. `spindle/gui/atmosphere.py`,
  `tests/test_v100_soak_memory.py`. The price: drawing uses more threads, so a change of cover takes
  more processor time in total for about two seconds.
- **Channel Points rows were built and rebuilt while their section was folded.** They exist now only while
  it is open. Requests of a list are read with three SQL texts instead of one for every length, and
  requests looked up for the inspector are let go after 64 others. `spindle/gui/points_attention.py`,
  `spindle/channel_points.py`. Opening the section again with 100 cases takes about 125 ms; with 20, the
  normal size, about 26 ms.
- **File names filled Python's table of shared strings.** Paths looked up all day doubled it for good, about
  1 MB. `spindle/motion/stills.py`, `spindle/local_export.py`, `tests/test_v100_shared_names.py`.
- **A colour change measured every blocklist rule and every Activity line again.** Opening Settings could
  hold the window for more than 100 ms beside a busy thread. `spindle/gui/blocklist_settings.py`,
  `spindle/gui/pages.py`, `tests/test_v100_soak_stall.py`, `tests/test_v100_activity_rows.py`.
- **A request settled while it was being sent lost the record that it was sent.** If the streamer marked it
  played or resolved in that moment, or its song was seen playing, the history had an empty outcome for an
  add that may have landed. No song was sent twice: 192 tests of the old code, and later random runs with
  thousands of sends, found none. The outcome is now kept, and only the answer to that one attempt can
  complete it. `spindle/queue_store.py`, `spindle/auto_queue.py`, `tests/test_v100_settled_while_sending.py`.
- **"Disconnect and delete" and a new Client ID could freeze the window for up to 5 seconds** while a request
  was being sent. Settings now says that it waits, looks again ten times a second for at most 30 seconds, and
  acts when the send is over. Nothing is deleted, signed out or switched during a send, as before.
  `spindle/music_service.py`, `tests/test_v100_wait_for_send.py`.
- **In Apple Music compatibility mode, points could be refunded on a guess.** A request whose first add was
  uncertain, sent again and then removed, got its points back although the song may have been added. It now
  goes to manual review, and the question before Clear Pending says so. `spindle/queue_store.py`,
  `spindle/channel_points.py`, `tests/test_stage1_rewards.py`.
- **A row removed in the moment it was made appeared as a small window** and took the focus. Qt shows what a layout
  was given a moment later, and by then the row was on its own. It could happen to Channel Points rows, the
  lines on Now, the setup guide, Stats and Studio's rules. They are now hidden first. `spindle/gui/widgets.py`
  `discard`, `tests/test_v100_parts_taken_out.py`.
- **A Channel Points choice made with the keyboard sent the keyboard to the logo**, where the next Enter left the
  page. It stays in the section now. `spindle/gui/points_attention.py`, `tests/test_v100_soak_memory.py`.
- **A closed Spotify account stayed in memory** until Python's next full clean-up. It is freed at once.
  `spindle/providers/spotify/account.py`, `tests/test_v100_account_release.py`.

Three small faults were found in the last set of captures. All were there in Stage 2. Tests:
`tests/test_v100_chosen_rows.py`.

- **The "Confirmed" box of Local integrations was a white square while it was off**, so it read as on. It is
  an empty outline now, and filled when it is on. `spindle/gui/widgets.py`.
- **A chosen row in the blocklist and the rewards list had Qt's bright blue**, with white words at 3.7:1. It has
  the album's colour now, 6.1:1 or more with every cover tried. `spindle/gui/widgets.py`.
- **A status in Up next could take a second line that its row had no room for.** `spindle/gui/thread.py`.

The run's rise of nine handles an hour came mostly from the tool, which kept every account and thread it had
seen (below).

## Findings F-01 to F-18

"Verified unchanged" means that the code the finding names did not change between the base and
`4b631a3`, and that its tests are still there. It does not mean the finding was tried again live.

| Item | Disposition | Code | Regression tests | Remaining risk |
| :-- | :-- | :-- | :-- | :-- |
| F-01 Spotify cover purge | fixed, extended by D-03 | `gui/covers.py` `forget_prefix`; `gui/artwork.py`; `ui.py` `_forget_spotify_artwork` | `test_disconnect_and_delete_removes_spotify_covers_from_every_view_and_cache`, `test_with_the_reader_running_only_the_new_sign_ins_cover_is_drawn` | Fakes only. Owner check with a real sign-in |
| F-02 Text typed while a request is sent | fixed earlier, tests kept | `gui/now.py` `local_request_text`; `ui.py` `local_done` | `test_text_typed_while_searching_is_kept_when_the_first_request_is_saved`, `test_a_pasted_sr_command_requests_the_song_once` | None known |
| F-03 Studio at small width | fixed offscreen, extended by D-11; **owner check** | `gui/studio.py` `_columns`, `_fit_head` | `test_status_is_never_clipped`, `test_studio_at_1100_by_700_keeps_status_and_delivery_readable` | No physical display was used |
| F-04 Memory and latency | fixed further by D-02 and D-15, and after the first four-hour run; **see the four-hour run on `957819c` in the evidence package** | `gui/now.py`, `policy.py`, `ui.py` `shutdown` | `test_pruning_never_runs_during_an_attempt`, `test_a_closed_window_is_freed` | Only the four-hour run can speak about growth over time. This report claims no plateau |
| F-05 Exact package, real services, real PCs | **owner check**, open | none | none | Nothing has been tried live in Stage 3 |
| F-06 Refused switch keeps its reason | verified unchanged | `gui/music_settings.py` `_hold_note`, `_still_refused` | `test_a_refused_switch_keeps_its_reason_until_the_state_changes`, `test_refusal_and_disconnect_notes_persist_through_refreshes` | None known |
| F-07 Bounded Twitch commands | fixed earlier; same file changed for D-06 | `twitch.py` bounded queue | `test_a_slow_search_never_stops_reading_and_replies_keep_their_order`, `test_a_full_queue_drops_the_command_says_so_and_never_answers_it` | Not tried with a real busy chat |
| F-08 One playback reader | fixed earlier; now starts after the window and stamps the sign-in | `media_monitor.py` `PlaybackMonitor`; `providers/playback_feed.py` | `test_one_playback_read_per_cycle_serves_the_window_and_the_worker`, `test_idle_reads_every_15_seconds_and_active_every_4`, `test_the_player_is_watched_after_the_window_is_up` | Read rate with a real account: owner check |
| F-09 Deletion and clean-up | storage code verified unchanged; its worker now counts at close, and the lists in memory are emptied too; a deletion now waits for a send without holding the window | `queue_store.py` `delete_provider`, `compact`; `music_service.py` `disconnect_and_delete` | `test_the_window_compacts_off_the_interface_thread_and_reports_when_done`, `test_disconnect_and_delete_is_one_step_with_intake_and_delivery` | Not tried with a real sign-in |
| F-10 One Spotify loop across switches | verified unchanged | `media_monitor.py` `_ensure_loop`, `_spotify_loop` | `test_rapid_switches_leave_exactly_one_loop_that_resumes_and_stop_ends_it` | None known |
| F-11 Nothing claimed while signed out | verified unchanged | `auto_queue.py` `_not_signed_in`, `_wait_for_sign_in` | `test_signed_out_nothing_is_claimed_sent_or_counted_and_it_is_said_once` | None known |
| F-12 Service named, link back | fixed earlier; **owner check** | `gui/data.py` `safe_link`; `gui/modes.py` `ProviderCredit`; `gui/dialogs.py` `AboutDialog` | `test_only_a_canonical_spotify_track_page_is_built`, `test_every_player_names_the_service_and_links_back_to_the_song` | Look on a real display. Terms are the owner's to review |
| F-13 First-run guide | fixed earlier, extended by D-12; **owner check** | `gui/onboarding.py` `SetupGuide` | `test_twitch_step_follows_the_connection_never_the_saved_client_id`, `test_the_last_step_is_reached_and_opened_without_a_mouse` | No new user has followed it |
| F-14 Cover limits and waits | limits kept; hand-over between workers changed by D-03 | `providers/spotify/covers.py` `MAX_COVER_BYTES`, `MAX_FAILED` | `test_a_429_wait_longer_than_the_retry_time_is_respected`, `test_the_failure_list_and_cover_bytes_are_bounded` | Fakes only |
| F-15 Clean songs and role limits | matching verified unchanged; blocklist lookup changed by D-02 | `matching.py` `choose`; `settings.py` `limits_for`; `policy.py` | `test_filter_prefers_the_clean_edition_of_the_same_song_and_delivers_it_as_clean`, `test_role_limits_default_to_everyone_and_follow_precedence`, `test_random_competing_rules_match_as_the_linear_matcher_did` | None known |
| F-16 Whole settings files, database close | fixed further | `settings.py` `write_atomically`; `queue_store.py` `close`; `ui.py` `keep_newest_inspections` | `test_concurrent_ui_preference_saves_leave_one_whole_file_and_no_temporaries`, `test_closing_the_store_checks_the_checkpoint`, `test_saving_settings_into_a_folder_that_refuses_files_is_an_answer_not_a_loop` | At close Spindle waits at most 250 ms for another reader of the database |
| F-17 Bounded catalog answers, old logins | catalog code verified unchanged; login clean-up made stronger | `catalog.py` `MAX_CATALOG_BYTES`; `twitch.py` `forget_saved_login` | `test_a_catalog_answer_over_one_megabyte_is_refused_unparsed`, `test_changing_the_client_id_deletes_the_previous_login_and_retries_if_refused`, `test_a_login_deleted_by_disconnect_is_not_saved_again_by_a_renewal_in_flight` | None known |
| F-18 Message timer, old versions | timer verified unchanged; the line it shows is also remembered, for clean-up | `queue_store.py` `_DOWNGRADE_GUARD`; `ui.py` `_show_local_feedback` | `test_an_earlier_message_timer_never_hides_a_newer_message`, `test_spindle_0_7_0_cannot_send_a_spotify_request_to_apple_music` | The 0.7.0 limit stays as documented. Copy the profile before any change of version |

## Findings D-01 to D-18

| Item | Disposition | Code | Regression tests | Remaining risk |
| :-- | :-- | :-- | :-- | :-- |
| D-01 Six qualification tracks | **owner check**, open | tools: `package_smoke.py`, `check_installer.py`, `stage3_migration.py`, `stage3_soak.py` | none of its own | The tools exist. Q3, Q4 and Q5 need the owner. Q1 needs a separate machine. Q2 counts only on the frozen commit. Q6 was run on `957819c` and counts for a later commit only under the exception in step 2 of the owner checklist |
| D-02 Speed and blocklist | fixed; **see the four-hour run on `957819c` in the evidence package** | `policy.py` `_Index`; `gui/now.py`; `ui.py` `refresh_queue` | `test_random_competing_rules_match_as_the_linear_matcher_did`, `test_a_redraw_reads_the_history_once_and_credits_no_further_back_than_twenty`, `test_now_is_drawn_once_on_return_and_its_first_frame_is_current` | Measured offscreen on a shared PC. With about 5,000 rules, each change of the list still holds its lock for 34 to 52 ms |
| D-03 Cover race | fixed | `providers/spotify/covers.py`; `gui/artwork.py`; `media_monitor.py` | `test_a_new_sign_in_shows_only_its_own_cover_whenever_the_earlier_one_lands`, `test_closing_keeps_nothing_of_a_cover_on_its_way`, `test_the_apple_music_cover_comes_back_after_a_visit_to_spotify` | Fakes only. One lock taken while an old song is cleared has no test of its own |
| D-04 Contrast themes | fixed offscreen; **owner check** | `gui/theme.py` `contrast_rules`; `ui.py` `_follow_contrast`; `gui/system.py` | `test_every_surface_is_readable_and_shows_its_focus`, `test_a_live_change_leaves_nothing_behind`, `test_the_normal_theme_is_exactly_the_colours_it_was` | No real theme, title bar, tray menu or Narrator was tried. A change holds the window for about 0.5 to 0.7 s |
| D-05 Same song, right request | fixed | `gui/data.py` `is_request_for`, `attribution` | `test_a_song_is_credited_only_within_its_provider_sign_in_and_id`, `test_the_export_checks_the_credits_own_provider` | Signing in again, even as the same person, is a new sign-in: earlier requests get no credit. The same is true when Spotify plays another ID for the song |
| D-06 End of a Twitch session | fixed | `channel_points.py`; `twitch.py` | `test_the_end_of_a_session_is_said_once_and_only_by_its_owner`, `test_a_session_lost_during_the_send_never_sends_twice`, `test_confirming_after_twitch_disconnected_changes_nothing_and_says_so` | Never run against real Twitch |
| D-07 Whole 2x captures | fixed | `tools/stage2_dpi.py` | `test_all_four_corners_of_the_grab_are_where_they_belong`, `test_a_2x_run_must_hold_every_page_and_compact_window_at_twice_its_size` | Simulated scales. Physical displays: owner check |
| D-08 Build, installer, updates, launch | engineering part done; **owner checks open** | `tools/build_candidate.py`, `tools/package_check.py`, `packaging/spindle.iss`, `spindle/updates.py`, `spindle/build_info.py` | `test_staging_holds_exactly_the_commit`, `test_the_installer_is_per_user_and_has_a_fixed_identity`, `test_no_check_before_the_notice_has_been_on_screen`, `test_exactly_one_plain_get_is_sent` | Signing was tried with stand-ins only. The update check never asked the real service. |
| D-09 Activity filter height | fixed offscreen | `gui/pages.py` `ActivityPage`; `gui/widgets.py` `Segmented` | `test_the_activity_filter_keeps_its_height_with_zero_one_or_many_lines` | None known |
| D-10 Owner or service | fixed, with a limit | `gui/data.py` `activity_kind`, `_OWNER_LINES` | `test_pausing_and_resuming_are_the_owners_decisions`, `test_lines_that_only_sound_like_a_decision_are_not_one` | It compares whole sentences. The log keeps no separate reason. A reworded message loses its label until the list is updated |
| D-11 Studio title, artist, length | fixed offscreen | `gui/studio.py` `_fit_head`, `PlayingLine`; `gui/widgets.py` `ElidedLabel` | `test_studio_keeps_the_status_strip_and_its_actions_whatever_plays`, `test_a_shortened_studio_title_ends_with_an_ellipsis_and_can_be_read_whole`, `test_the_inspector_always_shows_the_length_after_the_album` | At 1100x700 the progress bar is hidden |
| D-12 Now, pause and guide | fixed offscreen | `gui/now.py` `Hero`, `GuideScroll`; `gui/onboarding.py` | `test_a_sending_pause_is_said_once_and_intake_stays_apart`, `test_a_long_artist_takes_two_lines_and_leaves_the_title_two`, `test_the_guide_scrolls_with_the_keyboard_alone` | The guide is one more Tab stop |
| D-13 Prefix and Dismiss here | fixed | `commands.py` `request_words`; `channel_points.py` `dismiss` | `test_one_leading_request_command_is_not_part_of_the_song`, `test_dismissing_follows_what_was_shown_and_never_touches_spindle_s_own_reward` | Dismiss has no undo. Never run against real Twitch |
| D-14 Support bundle and export folder | fixed | `support_bundle.py` `_put_in_place`; `local_export.py`; `temp_files.py` | `test_a_file_that_stays_held_is_given_up_after_five_tries_and_kept`, `test_an_export_switch_that_is_not_a_boolean_never_gets_in`, `test_an_export_folder_swapped_for_a_junction_mid_write_is_left_alone` | Not tried with a real cloud folder, OBS or antivirus |
| D-15 Closed windows and links | fixed offscreen | `ui.py` `shutdown`, `_detach`; `uia2/bridge.py` `shutdown` | `test_shutting_down_twice_stops_each_part_once_and_in_order`, `test_the_database_stays_open_until_the_last_worker_is_done`, `test_a_file_link_is_never_replaced_or_removed_without_needing_rights_to_make_one` | See known limits. The test that makes a real symbolic link is skipped where Windows does not allow one |
| D-16 Split `ui.py` | **deferred** by the brief | none | `test_forbidden_modules_are_named` for the packaging part | The file grew from 2,252 to 2,691 lines. Done anyway: test, experiment and fake-provider code is left out of the package and refused by its check |
| D-17 Role limits and redemptions | fixed as help text | `gui/settings_form.py` `ROLE_NOTE` | `test_a_redemption_follows_everyones_limits_and_the_help_says_so` | Roles come only from chat badges, so this is a rule and not a gap |
| D-18 Points badge in Studio | **deferred** by the brief | none in Studio | none for a badge | No badge was added. Done anyway: the closing order, under D-15 |

## Where the audit's explanation did not hold

- **Blocklist scans caused the slow frames (D-02).** Not supported. With 5,000 rules the index saves
  0.6 to 0.8 ms for a request. With 0 or 100 rules there is no visible change. About 90 % of a slow
  spell was Spindle's own repeated work on the interface thread, not waiting for Python's lock.
- **"Under 5 microseconds" (D-02).** The lookup alone takes about 1 microsecond. The whole check of
  a song went from 319 to 390 down to 30 to 35 microseconds, because the names must be normalised
  first. A whole `!sr` went from 1,398 to 1,564 down to 770 to 824 microseconds.
- **An old cover answer given a new stamp (D-03).** The explanation of the CI failure was right. No
  path was found where an old answer took the new sign-in's stamp. The faults that were found are
  listed under A2.
- **"Connect Twitch" beside a full reward list (D-06).** That picture came from an invented state in
  the capture tool. A list left over after a change of account was real, and is fixed.
- **Listeners of the atmosphere held closed windows (D-15).** Only part of it. The main causes were
  a Qt class made for every window, the tray menu, the compact windows and an endless thread.
- **Pick contrast colours by brightness (D-04).** Replaced. Windows defines which colours belong
  together, so Spindle uses those pairs.
- **Find the owner's decisions by a word in the line (D-10).** This would also label songs whose
  title holds that word. Whole sentences are compared instead.
- **Missing 2x pages (D-07).** The scaling fault was real. The tool did already draw the full pages.
  They were missing from the audit's document.
- **Line numbers (D-14).** Two did not match the source. The faults they described were real.

## Measurements

**Stage 2 against Stage 3.** The same stress run as in the Stage 2 report: 3,000 commands at 20 a
second, 2,000 rules, the same seed. Two runs each, in the order 2, 3, 3, 2, offscreen, with fakes, on
the same PC with nothing else started. Both were measured with the Stage 3 copy of
`tools/stage1_stress.py`, which counts more. Stage 3 is the source at `52ce49e`.

| Delay, ms | Stage 2, two runs | Stage 3, two runs |
| :-- | :-- | :-- |
| 95 in 100 below | 20.5 / 19.1 | 11.7 / 12.2 |
| 99 in 100 below | 31.2 / 28.5 | 18.6 / 19.6 |
| longest | 103.8 / 89.6 | 74.6 / 85.8 |
| ticks more than 30 ms late | 85 / 58 | 7 / 3 |

Looking a song up in the blocklist took 110 and 119 microseconds in Stage 2, and 10.7 in Stage 3. No
run sent a blocked song, cleared a request that was being sent, or raised an error.

**An earlier comparison under a burst of chat.** 1,000 commands at 20 a second, three rounds of old and
new in turns. Offscreen, with fakes, on a PC that was doing other work at the time. New is the
source at `a9c3c05`. This is not the four-hour workload.

| Delay, ms | Before, three rounds | After, three rounds |
| :-- | :-- | :-- |
| 95 in 100 below | 18.2 / 21.3 / 20.0 | 11.7 / 10.9 / 11.3 |
| 99 in 100 below | 25.7 / 28.6 / 27.3 | 19.4 / 16.8 / 17.6 |
| longest | 68.3 / 112.5 / 102.2 | 49.1 / 29.2 / 61.8 |

The targets are 30 ms for 99 in 100, and 100 ms for the longest. Drawing Now again on return took
2.0 ms with 150 requests and 12.0 ms with 1,000 (medians).

**Windows opened and closed 24 times in one process.** Offscreen, with fakes. Spindle itself opens
one window for each start, so this shows what a close leaves behind, not what a streamer sees.

| | Before | After |
| :-- | :-- | :-- |
| closed windows still held | 24 of 24 | none |
| threads | 1 to 25 | 1 |
| handles | 559 to 1,639 | about 340 |
| private memory | 178 to 649 MB | 88 to about 100 MB |

Over 100 windows the new source went from 90.6 to 138.5 MB, about 0.5 MB a window. This was read as
free memory the process keeps. It was not proved.

**Contrast themes.** The checker looks at 37 surfaces with three invented themes. It found 340, 324
and 392 problems before, and none after. Controls without a visible focus ring went from 30, 44 and
45 to none of 187.

**Start-up.** Packages, on the same busy PC, on a separate desktop, six starts each. The comparison
script leaves out the first start after unpacking and takes the median of the others.

| Package | Seconds |
| :-- | :-- |
| 0.9.0 | 2.17 |
| Stage 3 before `b91c9cf` | 2.68 |
| Stage 3 after `b91c9cf` | 2.25 |

An idle PC will give other numbers. The figures for the frozen package are in the evidence package.

**The trial run, before and after its fixes.** 62 minutes of the four-hour workload at four times the
speed, 5,000 blocklist rules, offscreen, with fakes. No run had a duplicate, an exception or a network
attempt. The first two ended `CORRECT`. The third ended `CHANGED TREE`, because its changes were not
committed yet: it had the memory fixes, but not the second look before a Spotify call. The runs differ in
more than Spindle: the tool was corrected in between (below), and only the last two used the heap
`Spindle.exe` asks for. So the table shows where the candidate stands, not how much each fix gave.

| | Limit | First, `52ce49e` | Second, `09f33e4` | Third |
| :-- | :-- | :-- | :-- | :-- |
| private memory, highest | 120 MB | 174.9 MB, **missed** | 151.1 MB, **missed** | 115.4 MB |
| private memory, minute 60 | | about 157 MB | about 132 MB | about 104 MB |
| interface delay, 99 in 100 below | 30 ms | 11.9 ms | 3.3 ms | 3.7 ms |
| interface delay, longest | 100 ms | 170.8 ms, **missed** | 60.1 ms | 43.9 ms |
| idle CPU, Apple Music | 4 % | 1.6 % | 1.5 % | 1.9 % |
| idle CPU, Spotify | 2 % | 4.9 %, **missed** | 1.6 % | 1.6 % |

About 12 MB of the fall from the second to the third is not Spindle's own memory: 9 MB is the source text
that only a run from source keeps, and 3 MB the tool's own. The package does not get smaller by that. The
margin is small. Two runs of the same work with tests running beside them had an idle CPU with Spotify of
2.7 % and 3.0 %, over the limit; three on a quieter PC had 1.4 % to 1.6 %.

**A change of service and of song, one at a time.** Same tool, same heap, quiet PC. Five new processes
each for the switches (medians), one for the songs and one for the memory.

| | Before, `52ce49e` | After, `09f33e4` |
| :-- | :-- | :-- |
| first switch to Spotify, interface held | 39.5 ms | 30.9 ms |
| Disconnect and delete, interface held | 23.8 ms | 18.5 ms |
| CPU over the 3 seconds after a Spotify song change | 18.1 % | 8.9 % |
| memory after every page and player was opened once and 20 albums | 127.5 MB | 113.8 MB |

**The first four-hour run.** `3aa1f96`, real speed, 240 minutes, 5,000 blocklist rules, offscreen, with fakes, on
a quiet PC, on the segment heap. It ended `CORRECT`: 1,677 requests in chat, 511 taken, 329 songs played, 12
changes of service, 4 deletions. The right column is three runs of the corrected source `ae8d8f4` at four times
the speed, side by side, with other work on the PC. They are a comparison, not a qualification.

| | Limit | First four-hour run | Corrected, three fast runs |
| :-- | :-- | :-- | :-- |
| private memory, highest | 120 MB | 121.7 MB, **missed** | 119.4 / 118.0 / 118.8 MB |
| private memory, hour 1 to hour 4 | 3 MB | +5.7 MB, **missed** | +3.2, **missed** / +2.9 / +2.5 MB |
| its slope after hour 1 | look into it above 1.5 MB an hour | 1.6 MB an hour | 0.7 / 0.7 / 0.9 MB an hour |
| interface delay, 99 in 100 below | 30 ms | 1.0 ms | 4.5 / 4.4 / 4.6 ms |
| interface delay, longest | 100 ms | 123.6 ms, **missed**, once | 158.6 / 203.0 / 180.6 ms, **missed** |
| handles, hour 1 to hour 4 | 30 | +27, rising steadily | +2 / +2 / +2 |
| threads, hour 1 to hour 4 | 2 | 0 | 0 / 0 / 0 |
| idle CPU, Apple Music | 4 % | 1.3 % | 1.5 / 1.4 / 1.6 % |
| idle CPU, Spotify | 2 % | 1.8 % | 4.7 / 3.4 / 3.3 %, **missed** |

The long delays of the fast runs fell together with test suites that kept the disk busy: most of the recorded
ones waited for the database to reach the disk. The margins for memory are thin, and one of three missed.
So the next real four-hour run decides. It was made on 24 December 2026 on `957819c` and missed one of eight
limits: idle CPU with Spotify, 2.01 % against 2 %. The details are in the evidence package.

**The four-hour run's tool.** A trial run missed three limits: memory, the longest interface delay and
idle CPU with Spotify. Part of that came from `tools/stage3_soak.py` itself, so the tool was changed on
23 December 2026. No limit was relaxed. One check counts differently, the first below.

- A Spotify call of another thread within 50 ms of an answer that says to wait was already under way.
  It used to fail the run; now it is reported apart. A call sent later in the wait still fails it, and so
  does one sent again by the thread that was told to wait.
- A sign-in, a switch, a deletion and a page change each get a pass of the interface thread of their own,
  as separate clicks would. Before, one pass held three of them. Each pass is held to the same 100 ms.
- Each Spotify period now has one plain switch to Apple Music and back. It was never tried before, and a
  run without one is `INCOMPLETE`.
- In the quiet spells, where idle CPU is measured, fake Spotify songs play at normal speed. Before, they
  played three times as fast. The number of song changes in each spell stands beside its CPU figure. The
  verdict uses the worst spell with the window shown, and nothing is subtracted for the tool's own work.
- The three bursts of chat start at minutes 55, 115 and 205, with the window shown. Before, they fell in
  a quiet spell with the window hidden.
- The 5,000 blocklist rules are written once and loaded by the window as at any start. Before, the tool
  saved the whole file 5,000 times.
- Five minutes of tick times stay in memory, and the rest is read back from the disk at the end. Before,
  a four-hour run would have counted about 7 MB of them as Spindle's.
- The tool is started as a module (`python -m tools.stage3_soak`). By its path, 3 MB of its own parsed text
  counted as Spindle's. The text of the imported source files, 11 MB, is no longer kept either:
  `spindle/ui.py` drops it after its imports. A small PyInstaller test build held none of it, so this
  makes a run from source closer to the package and saves nothing in the package.
- The result names the heap Python used. `Spindle.exe` asks Windows for another one, the segment heap,
  so memory measured on a plain `python.exe` is not the memory of the package. Each sample also has the
  heap's allocated and committed memory and the step of the Windows timer.

- Changed again on 24 December 2026, after the first four-hour run. The tool no longer keeps closed accounts and
  ended threads, which were most of the rise in handles. It counts threads from the list of processes, about 9 ms
  instead of 50, and reads its files without filling Python's table of shared strings. A new table compares threads
  and handles at the same minute of each hour, for information. When a deletion has to wait for a send, the tool
  waits with it and then looks for double adds again. No limit, check or step of the plan was removed.

## Known limits left on purpose

- A theme change holds the window for about half a second.
- While Now is out of sight, its summary line and its latest activity lines are not kept current for
  assistive tools. They are current again when it is shown.
- In the normal theme, the request menu and the Ctrl+K list draw no background of their own, some
  controls have no focus ring, and Keep on top looks the same in the menu whether it is on or off.
  Settings, Support can scroll by 4 pixels.
- Building a window that fails half way keeps the pages made so far.
- If Twitch or the player watcher is still finishing when Spindle exits, the database may be left
  for Windows to close. One review run crashed while Python was exiting, after the window was gone.
  The cause was not found.
- When Twitch answers a chat reply with "too many requests", Spindle waits as long as Twitch says. Chat
  commands behind that reply wait too, `!block` included. In the trials that was about 3 seconds.
- A change of service is refused, with "Wait a moment, then switch", while a request is being sent. A deletion
  waits for the send for at most 30 seconds; if Spindle is closed in that time, nothing is deleted, and it must be
  asked for again.
- Opening a long list of Channel Points cases again, after **Show more** was used, takes longer than before.
- In Apple Music compatibility mode, which is off by default, a song seen playing in the moment before its add can
  leave the outcome empty. Its points then go to manual review.
- The panel in Settings for the service that is not in use keeps the album colours Spindle started with.
- Songs blocked while Spotify was in use stay in the blocklist after "Disconnect and delete".
- `!block song 2` counts in the queue as it is at that moment, not in the last `!queue` answer as `!remove 2`
  does. If the queue moved in between, another song is blocked. The answer in chat names it.
- Setup cannot see that 0.9.0 is open.
- Going from 0.9.0 to 1.0.0 makes no backup by itself, because the database version is the same. The
  profile must be copied by hand.
- A request placed before a new Spotify sign-in still counts as a duplicate, though it is not
  credited.

## What still needs a real desktop, an account or a decision

The steps are in [OWNER_CHECKLIST.md](OWNER_CHECKLIST.md).

- **Decisions:** all made by 26 December 2026. The owner still has to confirm that the current terms of
  Spotify, Twitch and Apple were read, and that the AI tools used meet the conditions in
  `docs/v0.9.0/APPROVAL.md`, section 2.
- **A separate Windows account or VM:** the installer with its real screens, an upgrade beside a
  0.9.0 folder, and a start without Python.
- **Accounts:** Twitch chat and redemptions, Apple Music delivery with a game in front, and Spotify.
- **Screens and hands:** 100 to 200 % scale, two monitors, keyboard, Narrator, real contrast themes,
  a cloud folder and OBS.
- **Film footage, the last independent review and the approval to publish.**

Nothing in this report is a claim of conformance to an accessibility standard, of tested use with a
screen reader, of a memory plateau, or of correct drawing on a physical high-DPI display.
