# Spindle and Spotify: privacy notice and terms of use

These apply when you use Spindle with Spotify. Spindle shows the short form in Settings, under **Music service**, before you sign in to Spotify.

## Privacy notice

**Who is responsible.** Spindle is made by Vatari. Spindle runs on your PC. Vatari does not run a server for Spindle and does not receive any of your data.

**What Spindle asks Spotify for.** When you sign in, Spindle asks your Spotify account for three permissions:

- read what is playing and on which device (`user-read-playback-state`, `user-read-currently-playing`);
- add songs to your queue (`user-modify-playback-state`).

Spindle uses the second permission only to add songs to your queue. It never starts, pauses, skips or moves playback, and never changes devices. It does not ask for your profile, e-mail address, playlists, library, followed artists or listening history.

**What Spindle keeps, and where.** Everything stays on your PC:

| What | Where | How long |
| --- | --- | --- |
| Your Spotify sign-in (a refresh token, with a random sign-in id that is not an account identifier) | Windows Credential Manager, entry "Spindle Spotify" | Until you choose **Disconnect and delete**, or change the Client ID |
| Your Spotify app's Client ID | Spindle's settings file | Until you remove or change it. If Windows would not delete the sign-in saved for it, Spindle keeps the Client ID until that sign-in is deleted or replaced |
| Songs requested while Spotify is in use: title, artist, album, length, whether Spotify marks it explicit, Spotify track ID and link, the viewer's Twitch name and ID, the sign-in id it was taken under, when it was requested, whether a clean version was asked for, and what happened to the request | Spindle's request database | Deleted 5 days after the request finishes, or at once with **Disconnect and delete**. If you ever restored a database backup, the copy Spindle kept of the database it replaced is not covered by the 5 days: Spotify requests in it stay until **Disconnect and delete** |
| Channel Points redemptions taken while Spotify is in use: the viewer's Twitch name and ID, the words they typed, the reward and its cost, Twitch's IDs for the redemption, whether the points were kept or returned, and why a request was refused | Spindle's request database | The viewer's name and ID, the words and the reason for a refusal are deleted 5 days after the points are settled, and the rest together with the request. If the points wait for your decision, the redemption stays until you decide; the request itself still goes after 5 days. **Disconnect and delete** removes the words at once, and for settled redemptions the viewer's name and Twitch ID. Twitch's IDs for the redemption stay for the rest of the 5 days, so that it is never taken twice. In a backup copy, the name, Twitch ID and words go at once |
| Covers of songs | Memory only | Until Spindle closes, you switch to Apple Music, you sign in to Spotify again, or you disconnect |
| What is playing now, and the readings before it (32 at most, a few minutes of playback) | Memory only | Until newer readings replace them, you change the Client ID or disconnect, or Spindle closes |
| Lines that can name those songs: what Activity and Studio say about a Spotify request, and Spindle's replies in Studio's chat | Memory only | Until Spindle closes, for 5 days, or until **Disconnect and delete** |
| Songs you or your moderators blocked while Spotify was in use: title, artist and Spotify track ID | Spindle's blocklist file | Until you remove them from the blocklist. They are your rules, so **Disconnect and delete** leaves them |

Spindle doesn't keep Spotify's own error messages, the contents of your Spotify queue, or anything about the songs you play yourself beyond those few minutes of readings and any song you block.

**What Spindle sends, and to whom.**

- **Spotify.** Spindle talks to Spotify's own sign-in service and Web API, and loads covers from Spotify's image server. To find a requested song, it sends Spotify the words the viewer typed after `!sr` or with a Channel Points reward, or the track ID from their Spotify link, without the viewer's name or ID.
- **Twitch chat.** Spindle sends song information that came from Spotify to Twitch, as chat messages in your own channel, when it answers viewers:
  - `!sr` or a Channel Points redemption: the title and artist of the song it found;
  - `!queue`: the titles and artists of the first waiting requests;
  - `!remove` (moderators): the title and artist of the request removed;
  - `!block song` and `!unblock song` (moderators): the title and artist of the song blocked or unblocked. `!block song` without a number names the song on your Spotify account at that moment, including one you chose yourself;
  - `!song` (or `!np`): the title and artist of whatever is playing or paused on your Spotify account at that moment, including songs you chose yourself, not only requests.

  Those messages are public to everyone in your chat. Twitch receives, shows and keeps them under Twitch's own terms and privacy notice, not this one. Spindle sends no covers, Spotify links or track IDs to chat. **Disconnect and delete** cannot remove messages already posted in chat.
- **Nowhere else.** Nothing else from Spotify leaves your PC, and nothing is uploaded to Vatari.
- **Not in local files.** A support bundle you save holds no Spotify song data, IDs or sign-ins, and local export writes blank files while Spotify is active (see [PRIVACY_LOCAL_FILES.md](PRIVACY_LOCAL_FILES.md)).

**Deleting your data.** **Disconnect and delete** in Settings:

1. signs you out of Spotify;
2. deletes the saved sign-in from Windows Credential Manager and checks it is gone;
3. decides the Channel Points of every Spotify request that is still open: returned if the song was never sent, completed if Spotify accepted it, and otherwise left to you. If you turned automatic returns off, those are left to you as well. It then removes the words viewers typed. For redemptions whose points are not settled yet, it keeps the viewer's name and Twitch ID until 5 days after they are;
4. deletes every Spotify request from Spindle's database and from Spindle's backup copies, then compacts the database so the deleted rows don't linger in the file;
5. drops every Spotify cover Spindle holds: its cover cache, the request rows, the Now page, Studio, Listen and the mini and micro players. A cover still downloading when you disconnect is thrown away when it arrives;
6. removes every line that can name a Spotify song from Activity, Studio's delivery steps and Spindle's replies in Studio's chat. A line still on its way is dropped. What viewers typed in chat stays, and so do lines about Apple Music, Twitch, settings and your own decisions. Stats counts again without the deleted requests.

All of this happens in one step: no Spotify request can be taken from chat or Channel Points or sent to Spotify while it runs. If a request is being sent at that moment, Settings says so and Spindle disconnects as soon as it is finished; if that takes longer than 30 seconds, or you close Spindle first, nothing is changed and you can try again. If Windows Credential Manager refuses to delete the saved sign-in, the requests are still deleted, Spindle never uses that sign-in again, and it tries to delete it each time it starts.

To also remove Spindle's access on Spotify's side, open your Spotify account's **Apps** page (https://www.spotify.com/account/apps/) and remove your app. Deleting Spindle's folder and `%LOCALAPPDATA%\Spindle` removes everything else except sign-ins saved in Windows Credential Manager. Before you delete them, use **Disconnect and delete Spotify data** and **Disconnect Twitch** in Settings, or remove the entries "Spindle Spotify" and "Spindle Twitch" in Credential Manager.

**Your rights.** All data Spindle holds is on your PC and under your control. You can delete it at any time as described above. Questions about this notice go to the contact on Spindle's GitHub page.

**Changes.** A new version of this notice comes with a new Spindle release and is listed in its release notes.

## Terms of use with Spotify

By connecting Spindle to Spotify, you agree to the following.

1. **Your own Spotify app.** You use Spindle with a Spotify developer app that you created and own. You are responsible for that app and for following Spotify's Developer Terms, Developer Policy and the Spotify terms of use that apply to your account, including any limits on use during public streams.
2. **Spotify gives no warranty.** Spotify provides its service and content "as is". Spotify makes no warranties or representations about Spindle or Spotify content, express or implied, including warranties of merchantability, fitness for a particular purpose and non-infringement, and is not liable for any damages arising from your use of Spindle.
3. **Spindle is responsible for Spindle.** Spindle's maker, not Spotify, is responsible for Spindle and for any support it gets. Spotify does not provide support for Spindle.
4. **No derivative works.** You may not modify or create derivative works based on the Spotify platform, the Spotify service or Spotify content (including covers and metadata) shown through Spindle.
5. **No reverse engineering.** You may not decompile, reverse-engineer, disassemble or otherwise try to derive the source code of the Spotify platform, the Spotify service or any related software, except where the law expressly allows it.
6. **Spotify content stays Spotify's.** Covers, song information and other Spotify content shown in Spindle belong to Spotify or its licensors. Spindle shows them only while you use it, with attribution, and doesn't let you save or share them.
7. **Spotify is a third-party beneficiary.** Spotify is a third-party beneficiary of these terms and may enforce them directly against you.
8. **Not endorsed.** Spindle is not made, approved, sponsored or endorsed by Spotify. Spotify is a trademark of Spotify AB.
9. **Broadcasting rights.** A music subscription does not give you the right to broadcast music. You are responsible for music licensing and the rules of the platforms you stream on.

Spindle itself is provided under its own licence (see the repository). Nothing in these terms limits rights you have under the law of your country.
