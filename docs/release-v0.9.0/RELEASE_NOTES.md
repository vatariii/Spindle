# Spindle 0.9.0

Spotify. Requests from your Twitch chat can now go to Spotify as well as Apple Music. Spotify works through a free Spotify developer app that you create and own, the same way Spindle already works with your own Twitch app. Apple Music works exactly as in 0.8.0 and stays the default.

**Download:** `Spindle-v0.9.0-Windows-x64.zip`. Extract it and run `Spindle.exe`. Checksums are in `SHA256SUMS.txt`. The build is not code-signed, so SmartScreen may ask you to confirm the first launch.

> **Not made, approved or endorsed by Spotify.** Spindle has no Spotify app of its own. Spotify's developer terms limit how apps may be used, including on public streams, and an app in development mode works only for the Spotify accounts you add to it. Check that your use fits Spotify's terms before you go live with it.

## What's new

- **Spotify as a music service.** Settings has a new **Music service** group. Choose **Apple Music** or **Spotify** under **Requests go to**. Spindle asks before switching and tells you what changes.
- **Your own Spotify app.** Setup takes a few minutes:
  1. Open the Spotify developer dashboard from Settings and create an app.
  2. Add the redirect address Spindle shows (`http://127.0.0.1:43827/callback`) and tick **Web API**.
  3. Paste the app's Client ID into Spindle. You never need the client secret.
  4. Choose **Sign in to Spotify** and allow access in your browser.

  Spotify Premium is needed to add songs to the queue.
- **Requests in chat work the same.** `!sr` takes a song and artist, or a Spotify song link (`open.spotify.com/track/…` or `spotify:track:…`). Playlist, album and short links are refused with a plain reason. `(clean)` picks a version Spotify doesn't mark explicit when there is one. `!queue`, `!song`, `!unrequest` and the moderator commands work as before. `!unrequest` only touches requests for the service in use.
- **Added to your Spotify queue.** Spindle adds each request to the end of your Spotify queue, one at a time, through Spotify's Web API. Spotify's queue has no Play Next, so a request plays after anything already queued there.
- **Honest about what Spotify confirms.** Spindle keeps three things apart: Spotify **accepted** an add (not proof that the song is in the queue or will play), a matching song was **seen playing** (not proof it was the request's own copy), and **confirmed** (Spindle read the song back in Apple Music; Spotify requests are never counted this way). Chat says a Spotify request was **received** and that Spindle will send it to Spotify; Studio, Stats and the Now page count Spotify requests as **accepted by Spotify**. If Spotify doesn't answer an add, Spindle never sends it again. It checks the queue, then holds the request for you: **Mark played** or **Mark resolved** settles it.
- **Now playing from Spotify.** Spindle reads what Spotify is playing every few seconds and shows it with Spotify's cover, labelled "Song and cover from Spotify". A request is marked played when Spindle sees it playing. Spotify covers are kept in memory only, and the window uses a neutral colour scheme for them instead of colours taken from the cover.
- **Rate limits respected.** When Spotify asks Spindle to wait, every call waits, adds and playback reads included. Spindle never works around a limit or Spotify's quota; it says in Activity and diagnostics that it is waiting.
- **Clear when something blocks delivery.** With no active Spotify device, a restricted device, an expired sign-in or a missing Premium subscription, requests wait and the Spotify status panel in Studio, Activity and Settings says why and what to do. Spindle never starts playback or switches devices for you.
- **Requests stay with the Spotify sign-in they came in under.** Each Spotify request is tied to the sign-in in use when chat sent it. After you sign in again (to the same or another Spotify account) or change the Client ID, waiting requests are set aside and nothing is sent. **Wake** sends one with the sign-in in use now, because you chose to; **Remove** drops it.
- **Disconnect and delete.** One button in Settings signs you out of Spotify, deletes the saved sign-in from Windows Credential Manager, deletes every Spotify request from this PC (including from Spindle's backup copies) and goes back to Apple Music, in one step: no request is taken from chat or sent while it runs. If Credential Manager refuses to delete the sign-in, Spindle never uses it again and tries to delete it each time it starts.
- **Settings speak of the service in use.** With Spotify in use, Delivery reads "Automatically add Twitch requests to Spotify", and Apple Music's own options (game-safe mode, compatibility mode, background delivery) are hidden until you switch back.
- **Disconnect Twitch.** Settings can now also leave Twitch chat and delete the saved Twitch login.
- **Safer switching.** Spindle switches only when nothing is being sent and no request of the current service is unresolved. Requests for the other service wait in Spindle until you switch back. They are never moved between services.

## Fixes

- **Request menus act on the request as they showed it.** In 0.8.0, if a request was placed while its menu was open, a stale **Remove** or **Mark played** could still succeed and Spindle would stop tracking a request that was already in Playing Next. Menus, row buttons and the Studio inspector now carry the state they showed, and nothing changes if the request moved on.
- **The copy of Playing Next is kept only while it is needed.** Before an add, Spindle saves the songs in Playing Next, to tell after a restart whether the add went in. That copy was kept for 30 days. It is now cleared when the request is confirmed, and at the next start for any finished request.
- **Switching waits for an Apple Music add in progress.** A switch can no longer land between Spindle choosing an Apple Music request and sending it.

## Privacy

What Spindle keeps from Spotify, all on your PC:

- **Your sign-in**, in Windows Credential Manager under "Spindle Spotify".
- **Requests made while Spotify is in use**, in Spindle's request list. Finished Spotify requests are deleted 5 days after they finish.
- **Covers**, in memory only, gone when Spindle closes or you disconnect.

Spindle asks Spotify only for permission to read your playback and queue and to add to your queue. It never asks for your profile, e-mail, playlists, library or listening history. Spotify's own error messages are never stored; Spindle keeps its own short descriptions.

What leaves your PC:

- **To Spotify:** sign-in, searches, playback reads and queue adds, through Spotify's own Web API.
- **To your Twitch chat:** when Spindle answers `!sr`, `!queue`, `!remove` or `!song`, the reply names the song's title and artist as Spotify gives them. `!song` names whatever is playing, including songs you picked yourself. Chat is public, and Twitch keeps those messages under its own terms. No covers, Spotify links or track IDs go to chat, and **Disconnect and delete** cannot remove messages already posted.
- **Nowhere else.** Nothing is uploaded to Spindle's maker.

The full notice and the terms for using Spindle with Spotify are in [SPOTIFY_PRIVACY_AND_TERMS.md](../SPOTIFY_PRIVACY_AND_TERMS.md).

## Upgrading

1. Quit Spindle from its tray icon.
2. Replace the program folder with the new one and start the new `Spindle.exe`.

Settings, request history and your Twitch login carry over. Apple Music stays the service in use until you choose Spotify.

0.9.0 uses the same request database layout as 0.8.0, so there is no database update and no new backup on first start. To go back to 0.8.0, run the 0.8.0 program folder. 0.8.0 keeps any Spotify requests but never sends them; choose **Disconnect and delete** first if you want them gone. Go back to 0.8.0, not 0.7.0. 0.7.0 knows only Apple Music; 0.9.0 marks its database so that 0.7.0 cannot send a Spotify request to Apple Music, but 0.7.0 then stops at that request and Apple Music requests behind it wait. Choose **Disconnect and delete** first if you must use 0.7.0.

## Requirements

- Windows 10 (recent build) or Windows 11, 64-bit.
- For Apple Music: the Apple Music app from the Microsoft Store, signed in with a subscription.
- For Spotify: a Spotify Premium account, the Spotify app (or any Spotify device) playing, and your own Spotify developer app.
- For Twitch: your own Twitch developer application, registered as a Public Client. Spindle needs only its Client ID, never a secret.

## How this release was checked

- **By hand:** an 11-item hands-on checklist against a real Spotify account and the Apple Music app (Spotify sign-in, requests, queue delivery, playback detection, compact players, staying signed in, switching, Apple Music delivery). All 11 passed.
- **Automated:** 1125 tests on simulated Spotify, Apple Music and Twitch, including the fixes made after the hands-on checks.
- **Simulated session:** 150 minutes of the real window and worker against simulated services, with injected faults. Nothing was added twice.

The results are recorded in [QUALIFICATION.md](QUALIFICATION.md).

## Known limitations

- **Spotify's terms.** Spotify has not reviewed or approved Spindle. Its developer terms may limit use on public streams. An app in development mode is limited to the accounts you add to it.
- **Append only.** Spotify's Web API adds to the end of the queue. Songs you queued yourself in Spotify play before a request.
- **"Accepted" is not proof.** Spotify accepts adds it may not play, for example when its queue is cleared or the device changes.
- **No active device, no requests.** Spotify needs a device that is playing or recently active. Spindle doesn't wake one.
- **Spotify search is Spotify's.** Results, availability in your country and the explicit flag come from Spotify. Spindle refuses a song Spotify marks as unavailable.
- Everything listed for Apple Music in 0.8.0 still applies.

## Checksums

```text
21df18fc2a49789e12718ea6c5a9b05b9efb9df03263ff48157d5535cd9468db  Spindle-v0.9.0-Windows-x64.zip
```

Created by Carlos · A Vatari project
