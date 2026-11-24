# Spindle — Resonance, refined design package

Status: design package for review. No production code has changed.
Supersedes the direction in `2026-11-24-resonance-design.md` (kept for history).
Mockups: `docs/design/resonance/v2/png/`; source pages in `docs/design/resonance/v2/`
(regenerate with `build_v2.py` and `build_motion.py`); viewer:
`docs/design/resonance/v2/index.html`. All songs, artists, viewers and numbers are
invented, covers are generated sample art, and mood palettes are hand-set to show
what colour extraction would produce.

## 1. Design strategy

**The room becomes the record.** The first pass placed artwork inside a dark
dashboard. The refined direction lets the current album become the room: its
colours, light and texture fill the whole window, and everything Spindle needs
to say sits inside that atmosphere with quiet, editorial confidence.

Four pillars:

1. **Album as atmosphere (the resonance field).** A heavily blurred copy of the
   cover, light from the cover's position, a vignette and fine film grain fill
   the window. Colour tokens from the cover tint the glow, rings, thread,
   progress, selected states, handles, focus rings and the primary button.
   Status colours (confirmed sage, waiting amber, attention coral) never change.
2. **Two signature motifs.** *Resonance rings*: thin concentric hairlines
   radiating from the cover, like grooves or sound waves; they expand once when
   a song changes. *The thread*: Up next hangs on a vertical thread spooling
   from the cover (a nod to the spindle), with nodes that carry each request's
   real state: next in Apple Music, in Spindle's line, or needs a look.
3. **Editorial type grammar.** Music is serif (song titles in Sitka, album names
   in Sitka italic), people are sans semibold (handles tinted with the album
   accent), system text is sans regular (Segoe UI Variable), numbers are
   Bahnschrift with tabular figures. The same grammar runs through every view.
4. **Calm intelligence.** Status is always truthful and quiet until something
   needs you. Spindle never claims a delivery it hasn't confirmed, and only one
   thing on screen moves continuously: the current cover.

The blend you asked for: Resonance gives the dashboard and immersive mode their
atmosphere; Broadcast Studio gives the Studio view its tables, inspector, live
chat and delivery steps; After Hours gives the restraint (one surface level, no
cards inside cards, status-light dots, framed detailing).

**Brand.** The wordmark stays typographic: "Spindle" in Sitka Display italic
with the Vatari apricot-to-lavender gradient, and an italic "S" as the rail mark.
This is a proposal; no new logo is invented.

## 2. The views (mockups)

| View | File | What it does |
|---|---|---|
| Resonance dashboard | `dashboard-oceanic.png` (+ champagne, romantic, submerged) | Default view: current song with square cover, requester attribution ("requested by @handle" or "picked by you in Apple Music"), progress, the thread of Up next with states and hover actions, activity, tonight's numbers, a command field (Ctrl K) and the stream signal line. |
| Studio | `studio.png` | Management: request table with tabs (Up next, Needs a look, Played, Removed, Chat), an inspector with the request's journey (received, matched, waiting at position N, placed with Play Next and confirmed, played) and the existing actions, live chat with outcomes, last delivery steps, request rules and diagnostics (Inspect Apple Music, attempt records). |
| Immersive | `immersive.png`, `immersive-controls.png` | Second monitor: 680 px cover, 104 px serif title, attribution, progress, quiet status, static preview of the next song. Controls (Dashboard, Full screen, Keep on top) appear on mouse movement and fade after three seconds. |
| Mini player | `mini.png` (320×480) | Artwork-forward: cover, title, artist and requester, progress, next song in Apple Music, two status lights. Keep on top, open dashboard, close. |
| Micro player | `micro.png` (380×120) | Edge-of-screen bar: cover, title, artist and requester, next song, progress line, status lights, keep on top. |
| Appearance and artwork settings | `settings-artwork.png` | Animated artwork on by default, Smart quality, freeze when paused, fixed rules for minimized windows and queue covers, atmosphere intensity, reduce motion, privacy note and cache control. |
| Motion prototype | `motion-demo.html` | Interactive: next song, request arrival, needs a look, Twitch reconnecting, session recap, reduce motion. |

Every status shown matches the current local behaviour: requests go in one at a
time with Play Next; the first waiting request "goes in when the request ahead
starts playing"; a confirmed one is "next in Apple Music"; an unmatched one
"needs a look" because nothing was added; removing a waiting request in
Spindle doesn't touch Apple Music because it was never sent.

## 3. Adaptive atmosphere

- **Extraction (once per album, off the UI thread):** downsample the static
  cover to about 48×48, cluster into five colours, then pick: *field* (largest
  saturated cluster), *glow* (most distinct luminous cluster), *accent* (most
  saturated mid-luminance cluster, lightened until text and focus uses reach
  WCAG contrast against the base), *base* (darkest cluster pushed to 6–9 %
  lightness), *ring* (field, lightened). Chroma is clamped so neon covers stay
  tasteful.
- **Brightness control:** bright covers get a darker veil and a quieter blurred
  copy, so champagne and blush moods stay readable (visible in the champagne and
  romantic mockups).
- **Fallback:** grey, missing or failed covers use the Vatari neutral palette
  (midnight base, apricot and lavender accents).
- **Transition:** tokens interpolate over 1.4 s and the backdrop crossfades
  between two pre-rendered fields. Painting happens only during the transition.
- **Intensity:** Off, Subtle (default), Rich, in Settings.

## 4. Animated artwork in the UI and interaction model

**Defaults (as requested):** animated artwork on, Smart quality, still-cover
fallback, queue art still only, decoding paused when minimized or hidden,
frozen frame when paused.

**Where it moves.** One motion player exists. It belongs to the most prominent
visible cover: immersive, then the dashboard hero, then the mini player. Every
other cover, including Up next, history, activity, the Studio header and the
micro player, shows its still image. Under Smart, covers drawn smaller than
about 120 px stay still, matching Tonearm's rule of not decoding motion for
tiny artwork.

**Track change sequence (Tonearm's behaviour, adapted):**
1. The still cover appears at once (Windows media thumbnail, upgraded to
   catalog art when sharper).
2. A lookup request with a new serial goes to the resolver worker.
3. When a validated video is ready and its first frame is decoded, it fades in
   over the still cover in 460 ms and loops.
4. A track change drops the old video immediately (the still cover underneath
   already matches), so a stale frame is never shown. The next track from the
   same album keeps the same video playing.
5. Pausing freezes the frame (default) under the same dim as the still cover.
6. Losing the video (decode error, file gone) fades back to the still cover.

**Retrieval, ported from Tonearm 0.2.0** (`src/obs/remote-motion-source.cpp`,
`src/obs/hls-cache.cpp`, `src/obs/motion-index.cpp`, `src/media/motion_resolver.cpp`,
`src/media/catalog_match.cpp`, `src/core/motion.cpp`):
- Local album index first: replays need no lookup.
- Ordered lookups to `artwork.m8tec.top/api/v1/artwork/search` (album artist and
  album, track artist and album, base album without edition words, last
  performer); stop at once on HTTP 429, 503 or no response.
- Strict identity: compatible album title (Deluxe equals Deluxe Edition, but
  conflicting editions never stand in for each other) and matching artist
  (full credit or first artist); soundtrack credits only after Apple's public
  catalog confirms the exact album, track and performer.
- Only HTTPS video URLs on `apple.com` or `mzstatic.com` hosts.
- HLS rendition choice that ignores I-frame previews and caps by quality
  (Smart and Balanced: 1080p H.264; Maximum: up to 2160p HEVC), then caches the
  complete short MP4 (or a local playlist for other finite, unencrypted layouts),
  100 MB per album.
- Fallback: find the album ID in the iTunes catalog and ask the service's
  album-link route.
- One worker thread: obsolete lookups are cancelled, duplicate requests merged,
  hits and misses cached with different lifetimes, timeouts of 2.5 to 4.5 s.

**Spindle additions:** a total cache budget with least-recently-used eviction
(Tonearm's total cache is unbounded), a Clear motion cache button, and playback
through Qt Multimedia (`QMediaPlayer` into a `QVideoSink`, no audio output),
painted into the rounded square. A spike confirmed this works in Spindle's Qt
(29 fps at about 12 % of one core for a small clip); real Apple assets will be
measured.

**Privacy (shown in Settings):** the lookup sends the current artist and album
name to an independent service that isn't run by Apple or Spindle; Apple ID and
listening history are never sent; videos are cached on the PC; turning the
feature off stops lookups.

**Licence note:** Tonearm's source is GPL-2.0-or-later and Spindle's repository
has no licence file. You own both, so you decide how the adapted code is
licensed; this should be settled before the code is ported.

## 5. Motion and interaction plan

Principles: one orchestrated moment per event; motion only answers a real state
change; nothing loops except the current cover, the placing node while Spindle
is placing a request, and the amber dot while Twitch is reconnecting; Reduce
motion (following Windows' animation setting by default) turns every movement
into an instant change and keeps covers still; no notification ever activates a
window or takes focus.

| Moment | What happens | Timing |
|---|---|---|
| New request arrives | Item opens into the thread with a short rise and fade, its node appears, the Up next count tints with the accent once, an activity line drops in | 520 ms, ease-out; activity 260 ms |
| Request being placed | Its node pulses softly while Spindle places it with Play Next; the status reads "Placing with Play Next" | 1.1 s loop, only while placing |
| Request confirmed | Node fills sage with one ripple; status crossfades to "Next in Apple Music, confirmed" | 520 ms ripple, 260 ms text |
| Request needs a look | Node becomes a coral diamond with two soft pulses; the signal line shows "1 needs a look" | 260 ms morph, 2 × 1.1 s |
| Song starts / next song moves into now playing | The next item's cover flies into the hero, the cover crossfades, title, artist, album and attribution leave and arrive in a 40 ms stagger, rings expand once, the queue closes the gap | 520 ms flight and crossfade, 260 ms text, 1.5 s rings |
| Album atmosphere | Colour tokens interpolate, backdrop crossfades | 1.4 s |
| Twitch connection | Reconnecting: amber dot breathing; connected: sage with one ripple; disconnected: coral, still | 2.4 s breathing period |
| Switching views | Content crossfades with an 8 px slide; the rail indicator glides | 200 ms, 260 ms |
| Entering or leaving immersive | The cover scales from its dashboard place into the immersive layout while the field deepens; controls fade after 3 s idle; Esc reverses | 450 ms; controls 300 ms |
| Session recap | A recap card rises from the activity area when chat disconnects at the end of a stream, or on demand; numbers appear without counting animations | 520 ms |

The prototype (`motion-demo.html`) implements these timings so they can be felt
before they are built.

## 6. Implementation plan (existing Qt app, minimal regression)

Guardrails: no behavioural change to `auto_queue.py`, `native_queue.py`,
`uia2/*`, `queue_store.py` or `commands.py`; the redesign reads existing state
and signals through view models. All 333 current tests stay green after every
phase, and new tests cover the view-model mapping and the single-renderer rule.

1. **Baseline:** measure the current build (startup, idle and minimized CPU,
   RAM, delivery latency) before changing anything.
2. **Theme engine:** design tokens, palette extraction and adaptive tokens as
   pure, tested functions; Windows font loading with fallbacks; dark caption
   via DWM; an AnimationHub that knows Windows' reduce-motion setting.
3. **Shell:** new main window with the rail and a page stack (Now, Studio,
   Activity, Stats, Settings), reusing the existing handlers (`refresh_queue`,
   `resolve`, `send_to_apple_music`, `add_local`, `open_settings`,
   `save_diagnostics`, `connect_twitch`).
4. **View models:** now playing (with requester attribution), queue (state
   mapping from the store), activity (structured events emitted alongside the
   existing log lines), session numbers from recorded data.
5. **Painted components:** field, rings, cover surface (still), thread
   delegate in a `QListView`, signal line, command palette for existing
   actions only (no global shortcuts).
6. **Media reader:** add playback position and the Windows media thumbnail to
   `AppleMusicMonitor` (read-only, media reading only).
7. **Animated covers:** port the Tonearm resolver, index and HLS cache to
   Python on one worker thread; the Qt Multimedia cover surface; settings with
   migration defaults; Tonearm's test cases ported; packaging of the Qt
   Multimedia FFmpeg plugin, with the size impact noted.
8. **Immersive, mini and micro:** separate windows; mini and micro use
   keep-on-top with show-without-activating and no focus acceptance, and have
   no text fields, so they never take focus.
9. **Settings page:** the existing settings regrouped (Twitch, request rules,
   delivery, appearance and artwork, diagnostics) plus the new appearance
   fields, backward compatible.
10. **Quality pass:** 100/125/150 % scaling, keyboard and screen reader names,
    contrast, long text, empty and error states, resource cleanup over many
    track changes, frozen-build check, before and after numbers, screenshots,
    rollback notes.

## 7. Decisions for you

1. Approve the refined direction, including the typographic wordmark and the
   italic "S" rail mark (or keep plain text).
2. Licensing of the code adapted from Tonearm (GPL-2.0-or-later today).
3. Total motion cache budget (proposal: 1 GB with least-recently-used eviction).
