# Spindle 0.9.0: owner checks before release

Two live checks only the owner can run: they need the owner's own Spotify account, Spotify app and Apple Music. Both run the **release candidate** in a **throwaway profile**, so the installed Spindle and its real profile are never opened. Neither check connects Twitch: requests are typed into Spindle's own request box, so nothing reaches a live channel or any viewer.

The candidate folder and its checksum are recorded in [QUALIFICATION.md](QUALIFICATION.md). Check the zip's SHA-256 against it before starting.

## Before both checks

1. Quit any running Spindle (tray icon, then **Quit**). Only one Spindle should run.
2. Open PowerShell and start the candidate with a throwaway data folder:

   ```powershell
   $env:LOCALAPPDATA = "$env:TEMP\spindle-090-check"; & "<candidate folder>\Spindle.exe"
   ```

   Everything Spindle saves goes into that folder. Windows Credential Manager is shared with the installed Spindle, but the checks below never connect Twitch, and Spotify uses its own entry ("Spindle Spotify").
3. Leave **Connect Twitch** alone.

## Check 1: Apple Music (about 10 minutes)

Covers the stale-menu fix, the attempt lock on the Apple Music path, and 0.8.0 rc2's background retry, which were checked by automated tests only.

1. Play a song in the Apple Music app. Spindle's Now view shows it within a few seconds.
2. In the request box at the top of Now, type `!sr` and a song you know, then Enter. Within about 30 seconds it should show as confirmed in Studio and appear in Apple Music's **Playing Next**.
3. Turn **Automatic requests** off in Settings > Delivery, type a second `!sr`, and open its menu in Studio. Leave the menu open, turn Automatic requests back on (from Settings, with the menu still open in Studio, or reopen it after) and wait until the request shows as placed. Then choose **Remove** from the menu you opened before. Expected: Activity says the request changed before your action and nothing was done. If the timing is hard to catch, skip this step; it is covered by automated tests.
4. With a request waiting, bring Apple Music to the front. Expected: Spindle stops that attempt, adds nothing, and tries again about 30 seconds after Apple Music leaves the front. Nothing is added twice.
5. Note anything unexpected in Activity.

## Check 2: Spotify (about 15 minutes)

Needs Spotify Premium and the Spotify app open on this PC (or any device signed in to the same account).

1. In Settings > **Music service**, read the panel. It should say plainly that Spindle is not made, approved or endorsed by Spotify, and what it keeps.
2. Choose **Open the developer dashboard**. Sign in with your Spotify account (you type your password; Spindle never sees it). Create an app:
   - Redirect URI: copy it from Spindle with **Copy** (`http://127.0.0.1:43827/callback`).
   - APIs: tick **Web API**.
3. Copy the app's **Client ID** into Spindle and choose **Save Client ID**. Expected: "Saved. Now sign in to Spotify."
4. Choose **Sign in to Spotify** and allow access in the browser. Expected: the page says you can close it; Spindle says "Connected to Spotify." The permissions Spotify lists should be only reading playback and the queue, and controlling playback (used only to add to the queue).
5. Under **Requests go to**, choose **Spotify** and confirm. Expected: Activity says requests now go to Spotify; the Now page shows what Spotify is playing, captioned "Song and cover from Spotify".
6. Play something in Spotify. Type `!sr` and a song in the request box. Expected within a few seconds: "Spotify accepted request #…", and the song appears at the end of Spotify's queue. When it plays, Spindle marks it played. One or two requests are enough.
7. Optional: type `!sr` with a Spotify song link (Share > Copy Song Link in Spotify). A playlist link should be refused with a reason.
8. Close the Spotify app on every device and wait a minute (a paused device can still count as active), then `!sr` once more. Expected: the request waits; the Spotify panel says there is no active playback device. Open Spotify and play something: the request goes in on the next try, within a few minutes.
9. Choose **Disconnect and delete Spotify data** and confirm. Expected:
   - a sentence saying it signed out, removed the saved sign-in and deleted N Spotify requests;
   - requests go to Apple Music again;
   - in Windows **Credential Manager** > Windows Credentials, there is no "Spindle Spotify" entry.
10. Optional: on https://www.spotify.com/account/apps/, remove the app's access. Delete the app in the developer dashboard if you don't want to keep it.

## After the checks

1. Quit the candidate.
2. Delete the throwaway folder: `Remove-Item -Recurse "$env:TEMP\spindle-090-check"`.
3. Tell Claude what happened at each step, especially anything unexpected. The results go into QUALIFICATION.md before the release review.

Nothing is published until you approve the finished product.
