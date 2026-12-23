# Local export (schema 1)

Spindle can keep a few small files up to date for OBS text sources and other apps on the same PC.
This page is the contract those apps can rely on. It describes Spindle 1.0.0 development builds
(Stage 2); nothing here says that any other Vatari app reads these files today.

Source: `spindle/local_export.py` (the exporter), `spindle/gui/export_settings.py` (the feed and
the Settings group), tests in `tests/test_stage2_export.py`.

## What it is, and what it is not

- **Off by default.** Settings → **Local integrations** → **Write song information to files**.
- **Apple Music only.** While Spotify (or any other provider) is active, the files are blank and
  `state.json` says `"status": "suspended"`. No title, artist, album, cover, queue entry, viewer
  name or cached earlier value from another provider is ever written. This is enforced inside the
  exporter, not only in the interface: it checks the active provider and the provider of the song
  and of every request itself.
- **Real song data needs the streamer's confirmation.** Spindle cannot tell whether a streamer may
  show song details on stream. Until the streamer ticks *I have checked that I may show this song
  information on my stream*, the exporter writes only a blank picture with
  `"suspended_reason": "permission_not_confirmed"`. **Write sample** always works and writes
  invented songs, so OBS can be set up without real data. (Decision taken without the owner: the
  brief asks for sample mode only "if permitted Apple export scope cannot be confirmed". Spindle
  cannot confirm it, so real-data export is built but gated behind this per-profile
  acknowledgement, default unchecked. The owner may replace it with a stricter gate.)
- **Not a broadcast licence.** Writing these files gives nobody the right to broadcast music or to
  show song details. That depends on music licences and platform rules.
- **Local files only.** No server, no port, no network, no upload. Network folders (UNC paths and
  mapped network drives) are refused. No images: no covers, no artwork files, ever, in schema 1.
- **Minimal data.** Song title and artist; optionally album, length and position; the waiting
  requests' titles, artists and statuses; viewers' display names only with their own separate
  opt-in (off by default). Never track IDs, links, account or viewer IDs, tokens, file paths, logs
  or error text.

## Where the files go

The streamer chooses a folder. Spindle writes into a child folder it creates there,
**`Spindle export`**, and nowhere else:

```
<chosen folder>\Spindle export\
    state.json          canonical, always written while export is on
    now_playing.txt     "Song and artist" chosen (default on)
    queue.txt           "Up next" chosen (default on)
    requester.txt       only with "Viewer names" turned on
    .spindle-export.json  Spindle's list of the files it made (not part of the contract)
```

Safety rules (all tested):

- The chosen folder must exist, be a plain local folder, and be outside Spindle's own data folder.
  Spindle never creates or deletes the chosen folder.
- No component of the chosen path, the `Spindle export` folder or any output file may be a
  symbolic link, junction or other reparse point (checked with `os.lstat`, `os.path.islink` and the
  Windows `FILE_ATTRIBUTE_REPARSE_POINT` attribute). Links are never followed or replaced.
- A folder synced by cloud storage (OneDrive and others) is refused when Windows shows it as a
  reparse point. Settings then names the reason and suggests a plain folder that is not synced, such
  as `C:\SpindleExport`, which the streamer creates. Windows does not always show a synced folder that
  way; one it does not show is accepted, and the sync program then uploads the files like any others.
- The folder and the file being replaced are looked at again at the moment of every swap and every
  removal: the folder must be the same one the write began with (by its file system identity), the
  file must not have become a link, and a file Spindle had not written yet must not have appeared
  meanwhile. Otherwise it is left alone. Windows offers no single step that checks and swaps, so an
  instant between the two remains.
- A `Spindle export` folder Spindle did not make (no manifest) is used only if it is empty.
- Spindle writes only `state.json`, `now_playing.txt`, `queue.txt`, `requester.txt` and its
  manifest. A file with one of those names that Spindle did not make (not in the manifest) is never
  overwritten or removed; Settings shows why.
- Removing files removes only names in the manifest, then the manifest, then the `Spindle export`
  folder **only if it is empty** (`os.rmdir`). Other files are never touched; nothing is ever
  emptied recursively.

## Writing

- Every file is written to a temporary file in the same folder (`.spindle-*.tmp`), flushed and
  fsynced, then swapped in with `os.replace`. A reader sees the old file or the new one, never part
  of either. Windows refuses the swap while a reader has the target open, so Spindle tries up to
  five times in about half a second, then reports the problem and tries again later (2 s, 5 s, 10 s,
  then every 30 s). Only a refused swap is tried again like this; a full disk or a folder that
  refuses new files is reported at once and tried again on the same later schedule.
  Leftover `.spindle-*.tmp` files from a crash are removed the next time the folder is opened; other
  `.tmp` files are left alone.
- `state.json` is written first and is authoritative. The text files are best-effort companions
  derived from the same picture. **Spindle does not promise that the files change together**; a
  reader that needs consistency reads `state.json` only.
- One writer thread does all the file work; the interface hands it the latest picture and never
  waits for the disk. Pictures that were not written yet are replaced by newer ones (one slot).
- One file that cannot be written does not stop the others: each is tried, `state.json` first, then the
  problem is reported and the file tried again. So a held `requester.txt` does not keep viewer names in
  `queue.txt` once Viewer names is off, and `state.json` keeps its heartbeat while a text file is
  held. Only a folder that takes no new files at all ends the round early.
- Unchanged content is not rewritten (per file). A change of song, play/pause or request list is
  written at once. A change that only moves the playing position is written at most once a
  second, and only while **Progress** is chosen and a song plays.
- A *generation* guards every write. A provider switch (from the thread that commits it), a
  Spotify disconnect while another provider is active, turning export off, choosing another
  folder, changing a choice, writing a sample or closing Spindle raises it; a write prepared under
  an older generation is dropped at the moment it would replace the file (the check and the swap
  happen under the lock that raises the generation).

## Lifecycle

| Event | Files |
| --- | --- |
| Export turned on (rights confirmed, Apple Music active) | Written at once, then on every change |
| Rights not confirmed | `state.json` `suspended` / `permission_not_confirmed`, text files empty |
| Another provider becomes active, or Spotify disconnects while active | Blanked at once: `suspended` / `provider_not_supported`; text files empty |
| Back to Apple Music | `suspended` / `provider_changed` for a moment, then filled again |
| A field turned off | Its data removed from `state.json` (null); its text file removed |
| Export turned off, or another folder chosen | Spindle's files and manifest removed from the old folder; `Spindle export` removed if empty |
| Spindle closes normally | `status: "stopped"`, text files empty |
| Spindle crashes | Files keep the last picture; `generated_at` stops advancing (see heartbeat) |
| Next start | Overwritten at the first change |
| Reset (Settings) | Export off, choices back to defaults, files removed |

Failures (permission denied, file in use, disk full, folder removed, a link found, clean-up that
could not finish) are shown in Settings under **Export status** as *Last problem*; the last
successful write time is shown too. Spindle never recreates a chosen folder that was removed.

Closing is the last chance to blank the files. If another program holds one of them open right
then, that file keeps its last content until Spindle starts again with export on; `state.json` says
`stopped` unless it was the one held. When turning export off, choosing another folder or Reset cannot
remove a held file, Settings says which one, and in which folder when it is not the one shown: close it
there, then choose **Remove files**. While export is on, **Remove files** then removes only what was
left in the earlier folder and leaves the files in use alone; with nothing left behind, or with export
off, it removes the files in the chosen folder too. A folder on a drive that is not connected counts as left
behind; one that was deleted does not. Spindle remembers such folders until it closes. After that, delete
the files by hand, or choose that folder again and then **Remove files**.

## `state.json`

UTF-8 without a byte-order mark, LF line endings, 2-space indented JSON object. Strings are JSON
escaped (`json.dumps`, non-ASCII kept as is). Every key below is always present; data that is
unavailable or not chosen is an explicit `null`.

| Key | Type | Meaning |
| --- | --- | --- |
| `schema_version` | integer | `1`. A new major shape gets a new number; readers should refuse numbers they do not know. Keys may be **added** within version 1; readers must ignore unknown keys. |
| `revision` | integer ≥ 1 | Increases with every write of this file within one Spindle run (heartbeat rewrites included). Restarts at 1 when Spindle starts again. |
| `generation` | integer ≥ 1 | The exporter generation the write belongs to (increases on switches and reconfiguration within a run). |
| `started_at` | string | When this Spindle run first wrote, UTC, `YYYY-MM-DDTHH:MM:SS.mmmZ`. Order writes across runs by (`started_at`, `revision`). |
| `generated_at` | string | When this file was written, same format. |
| `heartbeat_seconds` | integer | `30`. While export runs (including suspended), the file is rewritten at least this often. A `generated_at` older than about three heartbeats means Spindle stopped writing (closed, crashed, or the disk refused). |
| `status` | string | `playing`, `paused`, `idle` (Apple Music active, no song known), `suspended`, `stopped` (Spindle closed), `sample` (invented data from Write sample). |
| `suspended_reason` | string or null | With `suspended`: `provider_not_supported`, `provider_changed`, `permission_not_confirmed`. Otherwise null. |
| `provider` | string or null | `"apple_music"` when real data may be exported (`playing`, `paused`, `idle`); null otherwise. |
| `playing` | boolean or null | Whether the song is playing; null when unknown or suspended. |
| `now_playing` | object or null | See below. Null when nothing plays, Song and artist is off, or suspended. |
| `queue_total` | integer or null | How many requests Spindle holds for Apple Music (may exceed the 25 listed). Null when Up next is off or suspended. |
| `queue` | array or null | Up to **25** entries, in Spindle's order. Null when Up next is off or suspended; `[]` when empty. |

`now_playing`:

| Key | Type | Notes |
| --- | --- | --- |
| `title` | string, 1–200 chars | |
| `artist` | string, 0–200 chars | |
| `album` | string (1–200) or null | Only with **Album** chosen. |
| `duration_ms` | integer or null | Only with **Progress** chosen. |
| `position_ms` | integer or null | Only with **Progress**; position when written (≤ duration). Interpolate with `generated_at` while `playing`. |
| `is_request` | boolean | The song matches a request Spindle took (a viewer's or the streamer's own). |
| `requester` | string (1–64) or null | The viewer's display name, only with **Viewer names** on and only for a viewer's request. |

`queue[]` entries:

| Key | Type | Notes |
| --- | --- | --- |
| `position` | integer | 1-based, within this list. |
| `title` | string, 1–200 chars | |
| `artist` | string, 0–200 chars | |
| `status` | string | See below. |
| `requester` | string (1–64) or null | Only with **Viewer names** on; null for the streamer's own requests. |

Request statuses are honest about what Spindle knows. Apple Music placement is verified, so there
is no "accepted" state in this export:

- `confirmed`: Spindle saw the song in Apple Music's Playing Next (verified placement).
- `sending`: being placed with Play Next now.
- `checking`: sent; Spindle is confirming it without sending it again. Not yet verified.
- `waiting`: in Spindle's line, not sent yet (also while automatic sending is paused).
- `needs_attention`: the streamer has to decide; it will not play on its own.

Text rules for every string (also in the text files): control characters, Unicode bidirectional
embedding/override/isolate characters and the BOM character are removed; any run of white space
(newlines and tabs included) becomes one space; leading and trailing space is trimmed; a longer
value is cut to its limit with `…` as its last character.

### Example

```json
{
  "schema_version": 1,
  "revision": 42,
  "generation": 3,
  "started_at": "2026-12-16T19:58:02.114Z",
  "generated_at": "2026-12-16T20:14:31.020Z",
  "heartbeat_seconds": 30,
  "status": "playing",
  "suspended_reason": null,
  "provider": "apple_music",
  "playing": true,
  "now_playing": {
    "title": "Harbour Lights",
    "artist": "Wren Calloway",
    "album": null,
    "duration_ms": null,
    "position_ms": null,
    "is_request": true,
    "requester": null
  },
  "queue_total": 2,
  "queue": [
    {"position": 1, "title": "Copper Rain", "artist": "Ivy Calder", "status": "confirmed", "requester": null},
    {"position": 2, "title": "Slow Static", "artist": "North of Nowhere", "status": "waiting", "requester": null}
  ]
}
```

Suspended (another provider active, or rights not confirmed):

```json
{
  "schema_version": 1, "revision": 43, "generation": 4,
  "started_at": "2026-12-16T19:58:02.114Z", "generated_at": "2026-12-16T20:15:02.500Z",
  "heartbeat_seconds": 30, "status": "suspended", "suspended_reason": "provider_not_supported",
  "provider": null, "playing": null, "now_playing": null, "queue_total": null, "queue": null
}
```

## Text files

UTF-8 without a byte-order mark, no trailing newline, cleaned as above.

- `now_playing.txt`: `Title — Artist` (or just the title when there is no artist). Empty when
  nothing plays or export is suspended/stopped.
- `queue.txt`: one line per waiting request, `1. Title — Artist`, plus ` (requested by Name)` with
  Viewer names on. At most *Songs listed in queue.txt* lines (1–25, default 5). Requests that need
  the streamer's attention are left out (they are in `state.json`). Empty when there are none.
- `requester.txt`: only with Viewer names on. The display name of the viewer who requested the
  current song, or empty.

## OBS setup

1. In Spindle: Settings → Local integrations. Choose a folder, tick the rights confirmation if it
   applies to you, turn on **Write song information to files**. (Or click **Write sample** first.)
2. In OBS: Sources → **+** → **Text (GDI+)** (Windows) or **Text (FreeType 2)**.
3. Tick **Read from file** and choose `now_playing.txt` (or `queue.txt`, `requester.txt`) inside
   `Spindle export`. **Copy path** in Spindle copies the folder location.
4. Style the text in OBS as usual. OBS rereads the file when it changes; an empty file shows
   nothing, so the source disappears while nothing plays or export is suspended.

## Example reader (no plugin, no dependency)

```python
import json, time
from datetime import datetime, timezone
from pathlib import Path

STATE = Path(r'C:\path\you\chose\Spindle export\state.json')

def read_state():
    for _ in range(5):                       # the file may be swapped at this instant: try again
        try:
            state = json.loads(STATE.read_text(encoding='utf-8'))
            break
        except (OSError, ValueError):
            time.sleep(0.05)
    else:
        return None
    if state.get('schema_version') != 1:
        return None                          # a shape this reader does not know
    written = datetime.fromisoformat(state['generated_at'].replace('Z', '+00:00'))
    age = (datetime.now(timezone.utc) - written).total_seconds()
    if age > 3 * state.get('heartbeat_seconds', 30):
        return None                          # Spindle is not writing any more (closed or crashed)
    return state

state = read_state()
if state and state['status'] in ('playing', 'paused') and state['now_playing']:
    song = state['now_playing']
    print(f"{song['title']} — {song['artist']}")
```

## Compatibility

- Schema 1 readers must ignore keys they do not know and must accept `null` for every value
  documented as nullable. New statuses or reasons are a compatible addition only if readers treat
  unknown values as "show nothing".
- A breaking change gets `schema_version: 2`; Spindle does not write two versions at once.
- File names are fixed for schema 1. The manifest is Spindle's own bookkeeping and may change.
