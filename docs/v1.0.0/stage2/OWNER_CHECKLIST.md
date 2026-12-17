# Spindle v1.0.0 Stage 2: owner checklist

What only the owner can do or decide before Stage 2 is accepted. Nothing here was done on the
owner's behalf: no merge, tag, release, account change, reward change, purchase or submission.
Branch: `feature/v1.0.0-stage2` (development preview `1.0.0.dev2`), built on the Stage 1 branch.

## 1. Before you start: a safe test profile

Never try this on your only real profile.

- Open a new PowerShell window and point Spindle at an empty folder for that window only:
  `$env:LOCALAPPDATA = "$env:TEMP\spindle-stage2-test"` then run Spindle from the branch
  (`python -m spindle` in the branch folder, with the project's virtual environment).
- Windows Credential Manager is shared by every profile. Spindle keeps the Twitch login there per
  Client ID, so use a separate Twitch test application (its own Client ID) for this profile, or the
  login saved for your real one is used. Do not sign in to Spotify in the test profile unless you
  mean to; the Spotify sign-in is also kept in Credential Manager ("Spindle Spotify").
- Leave Channel Points off unless you choose to test them on a test channel (section 4).

## 2. Ten-to-fifteen-minute smoke test

Each step names what you should see. Anything else is worth a note.

1. **First run (1 min).** A new profile opens on Now with the setup guide: Connect Twitch, Start
   music, Test a request. Nothing is ticked just because a Client ID is saved. Its close button
   hides it; Ctrl+K and typing `Setup guide`, or About → **Open the setup guide**, brings it back.
2. **Twitch (2 min).** Connect Twitch from the guide. Without a Client ID it takes you to the field
   in Settings, not a dialog. The developer site opens only when you click its link.
3. **Music (1 min).** Start a song in the Apple Music app. The guide's second step ticks, the Now
   stage shows the song and art, and the credit reads "Apple Music".
4. **Test a request (2 min).** Use **Show a simulated request** in the guide: it says "nothing is sent" and no
   request appears in Studio. Then type a song in the request box on Now and press Enter: it joins
   Up next. Paste `!sr some song` into the box: it is requested once, without `!sr` in the search.
   Type something new while a request is searching: your new text stays.
5. **Pauses (1 min).** On Now, click **Requests open** (or Tab to it and press Space) to pause
   requests: chat requests are refused, waiting songs still go. In Studio, **Pause sending**: the
   pill on Now and the status line both read **Sending paused**, and requests still arrive.
6. **Studio (2 min).** Shrink the window to its minimum (1100x700). Status words are never cut off,
   each row shows **More**, and the Inspector says why a request is where it is and what you can do.
   Select a row, let a new request arrive: the selection and scroll stay put. Try the source and
   status filters and **Clear N waiting…**.
7. **Activity and Stats (1 min).** Activity labels each line (request, confirmed, accepted, seen
   playing, your decision, needs you). Stats counts one music service at a time and shows a dash
   for anything that service cannot report, never a zero it did not measure.
8. **Settings (2 min).** Groups: Music service, Twitch, Delivery, Request rules, Blocklist,
   Channel Points, Appearance, Local integrations, Support. In Blocklist, add a few entries, filter
   by kind, search, edit one, unblock two (it asks first). Request rules → **Only while live** says
   offline and not-known-yet requests are **refused**.
9. **Compact players (2 min).** Ctrl+Shift+L for Listen, Ctrl+Shift+M for the mini player, and the
   micro player from the mode menu. Each names "Apple Music" and keeps the window you were typing in
   focused when the song changes. Change songs quickly: it ends on the newest song.
10. **Support (1 min).** Settings → Support → **Save a support bundle…**: read the preview, save it
    somewhere outside `%LOCALAPPDATA%\Spindle`, open the zip and check nothing in it is personal.

## 3. Things to check on your real displays (the evidence is offscreen only)

All screenshots in the evidence ZIP are offscreen Qt renders labelled SYNTHETIC. They do not show
what Windows scaling, your GPU or a real screen does.

- [ ] Alienware and ASUS: Now, Studio, Settings (Blocklist, Channel Points, Local integrations),
      Listen, mini and micro at 100 %, 125 %, 150 % and, where offered, 200 % Windows scaling.
      Known from the offscreen sweep: on the narrowest mini and micro sizes the band text can be cut
      off. Note whether that happens on a real screen.
- [ ] Windows contrast themes (Settings → Accessibility → Contrast themes): Spindle switches to
      system colours. **Known partial:** with a light contrast theme some text stays light on dark.
- [ ] Keyboard only: Tab / Shift+Tab through Now, Studio and Settings; Enter and Space activate;
      Escape closes dialogs; F1 lists the shortcuts. Shortcuts work only while Spindle's window is
      active, never in a game.
- [ ] Narrator: turn it on and move through Now and Studio. Note what it reads. Nothing here claims
      screen-reader support until you have heard it.
- [ ] **Reduce motion** (Spindle's own setting and Windows' "Animation effects"): track changes
      are instant.

## 4. Channel Points (only on a channel you choose to test with)

Spindle never changes anyone's points without your click and a confirmation. The automated tests
never touched Twitch.

- [ ] Decide whether Channel Points belong in 1.0.0 at all. They stay off by default and Apple
      Music only.
- [ ] If yes, on a test channel: after Twitch connects with Channel Points on, a paid request's
      Inspector shows a points line. **Refund**, **Complete** and **Leave to me** appear only where
      valid, irreversible ones ask first, and a reward Spindle did not create links to Twitch's own
      reward queue instead. **Known limit:** these choices are offered only after Twitch has
      connected with Channel Points on in the current run; before that the line explains why.
- [ ] Check that a decision made in a dialog that has gone stale (the redemption changed meanwhile,
      or another account is signed in) is refused, not applied.

## 5. Decisions only you can make

- [ ] **Local export with real song data.** Spindle cannot confirm whether you may show Apple Music
      song details on stream. Real-data export is built but stays blank until the streamer ticks
      *I have checked that I may show this song information on my stream*; **Write sample** always
      works with invented songs. Keep that gate, make it stricter, or ship sample-only.
- [ ] Read "Decisions made without the owner" in REPORT.md and say which to change.
- [ ] Privacy text: `docs/PRIVACY_LOCAL_FILES.md` (new) and the line added to
      `docs/SPOTIFY_PRIVACY_AND_TERMS.md` are drafts for your review, not legal advice.

## 6. Still open (later gates, not Stage 2)

- [ ] F-05: the exact v1.0.0 binary, real Twitch, Apple Music and Spotify runs, platform and API
      verification and cross-PC checks (Stage 3).
- [ ] F-04: the 4-hour instrumented soak; the memory plateau is not verified.
- [ ] The 0.9.1 privacy hotfix (`hotfix/v0.9.1-privacy`, fix `7d767e0`, report `d00c489`) is still
      separate and unreleased. Stage 1 and Stage 2 contain its fix; publishing it is your call.

## 7. Housekeeping

- [ ] `feature/v1.0.0-stage2` was pushed for CI only; nothing was merged or tagged.
- [ ] The Stage 2 worktrees (`Spindle-stage2-support`, `-onboarding`, `-export`, `-points`,
      `-studio`, `-compact`, `-settings`, `-evidence`) are merged and can be removed when
      convenient; their branches were kept and not pushed.
- [ ] `INQUIRY_DRAFT.md` stays unsent.
