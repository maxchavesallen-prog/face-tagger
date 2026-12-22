# Face Tagger: a private friend face tagger for Claude

A local MCP server that lets Claude recognise the friends and family you enroll, in photos on your own PC.
Face detection and matching run on your CPU. No photo or face data leaves the computer.

**What it does:** you enroll a friend by name with a few photos, and Claude can then say who is in other photos.
**What it won't do:** it only knows people you enrolled by name. It never tries to identify strangers, and it has no web lookup.

## Tools Claude gets

| Tool | What it does |
| --- | --- |
| `scan_library(folders?)` | Scan your whole photo library (`Pictures`, including iCloud Photos) in the background and group faces that look alike. Safe to re-run; only new photos are read. |
| `scan_status()` | How far the scan is, and how many groups are waiting for a name. |
| `next_unnamed_group()` | The most common face without a name, as a grid of thumbnails (also opened on screen), so Claude can ask "who's this?". |
| `name_group(group, name)` | "That's Sam." The group's clearest faces become Sam's reference photos. Merges if Sam already exists. |
| `skip_group(group)` | A stranger, or someone you don't want to name. It isn't shown again. |
| `forget_library_scan()` | Delete all face thumbnails and groups from the scan. Named people stay enrolled. |
| `enroll_face(name, image_paths, face_index?)` | Save 3 to 5 reference photos of a person. Refuses photos that look like someone else or that are already saved. |
| `enroll_folders()` | Enroll everyone in `Pictures\People`: one folder per person, named after them. Safe to re-run; only new photos are added. |
| `open_people_folder(name?)` | Create a person's folder and open it in File Explorer, ready for you to drag photos in. |
| `enroll_clipboard(name, face_index?)` | Save the face in the photo you pasted as one of `name`'s reference photos ("this is Sam"). |
| `identify_clipboard()` | Who's in the image on your clipboard. This is what Claude uses when you paste a photo into the chat. |
| `identify_latest(folder?)` | Who's in the newest image in iCloud Photos, Downloads, Screenshots or Desktop (or a folder you name). Used for photos you just took on your phone. |
| `identify_faces(image_path)` | Every face in a photo, each marked `match`, `not_sure` (with a best guess), `unknown` or `too_small`. |
| `scan_folder(folder, person?, recursive?)` | Tag a folder: which enrolled people appear in which photos. Up to 500 images per call. |
| `list_people()` | Who is enrolled and how many reference faces each has. |
| `delete_person(name)` | Permanently delete someone's face data. |

## Setup on Windows (about 10 minutes)

1. Make sure Python is installed (any version, so the `py` launcher exists). The installer adds Python 3.12 itself if needed.
2. Put this `face-tagger` folder somewhere permanent, such as `C:\Users\<you>\face-tagger`. Claude runs it from there.
3. Open PowerShell in that folder (Shift + right-click inside the folder, **Open PowerShell window here**) and run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```

   If Windows opens the file in Notepad instead, right-click `install.ps1` and choose **Run with PowerShell**.
   The installer uses Python 3.12 and installs it with winget if it's missing, because onnxruntime has no
   wheels for 32-bit or very new Python versions.

   This creates a private Python environment in `.venv`, installs the packages, downloads the two face models
   (about 290 MB, checksum-verified) and adds the server to Claude Desktop's config.
4. Fully quit Claude Desktop (right-click its tray icon, **Quit**) and open it again.
   Under **Settings > Developer** you should see `face-tagger` as running.
   The installer also registers it with Claude Code (in `~\.claude.json`), so Remote Control sessions get it too.

### If Claude Desktop doesn't show it

Newer Claude Desktop versions may not pick up the config file. Install it as an extension instead: build
`face-tagger.mcpb` with `npx @anthropic-ai/mcpb pack mcpb face-tagger.mcpb` (or use the one you were given), then
press Win+R, paste `%USERPROFILE%\face-tagger\face-tagger.mcpb` and press Enter, and click Install.
The extension only starts the copy that `install.ps1` set up in your home folder.

### Adding it to Claude by hand

If the installer couldn't find Claude's config, open **Settings > Developer > Edit Config** in Claude Desktop and add:

```json
{
  "mcpServers": {
    "face-tagger": {
      "command": "C:\\Users\\<you>\\face-tagger\\.venv\\Scripts\\python.exe",
      "args": ["C:\\Users\\<you>\\face-tagger\\run_server.py"]
    }
  }
}
```

For Claude Code instead of Claude Desktop:

```powershell
claude mcp add face-tagger --scope user -- "C:\Users\<you>\face-tagger\.venv\Scripts\python.exe" "C:\Users\<you>\face-tagger\run_server.py"
```

## Getting phone photos onto the PC (iPhone + iCloud)

1. On the iPhone: **Settings > [your name] > iCloud > Photos**, turn on **Sync this iPhone** (iCloud Photos).
2. On the PC: install **iCloud for Windows** from the Microsoft Store and sign in with the same Apple ID.
3. In iCloud for Windows, turn on **Photos** and click **Apply**. Photos appear under `%USERPROFILE%\iCloudPhotos` (older versions: `Pictures\iCloud Photos`); the tagger checks both.
4. You don't need to download your whole library. Photos can stay "online-only" to save disk space:
   the tagger checks dates without downloading, and only downloads the one photo it reads.
   iPhone HEIC photos are supported.

New photos usually reach the PC within a few minutes. Low Power Mode on the iPhone, or no Wi-Fi or mobile data,
pauses the upload. The PC has to be on with iCloud for Windows running.

## Using it

**Name people straight from your library (easiest).** Say "let's name people". Claude starts a scan of your
`Pictures` folder (iCloud Photos included), then shows you the face that appears most often and asks who it is.
Answer "that's Sam", "skip" for a stranger, or "that's Sam again" for a second group of the same person,
and it moves on to the next most common face. Stop whenever you like; the next time you say it, it carries on.
Notes:

- The first scan reads every photo, so it takes a while (very roughly a few seconds per photo). You can start
  naming the moment the first groups appear. If Claude is closed mid-scan, the next scan picks up where it stopped.
- iCloud photos that are online-only are downloaded one at a time and set back to online-only after reading.
- One person often ends up in two or three groups (beard, sunglasses, age). Give them the same name and they merge.
  Occasionally a group mixes two people; say so, and skip it.

**Enroll people with folders (easiest).** Say "make a folder for Sam". Claude opens `Pictures\People\Sam` in
File Explorer. Drag 3 to 5 clear photos of Sam into it, do the same for everyone else, then say "enroll everyone".
Add more photos later and say it again: only the new ones get added. A group photo works once the person has a
solo photo saved, because the tagger picks the face that matches them.

**Or enroll by pasting.** Open a clear photo of the person on the PC, copy it (Ctrl+C), paste it into the
chat and say "this is Sam". Do that with 3 to 5 different photos of each person. For a group photo, say which
one they are ("Sam is on the left").

**Paste a photo and ask.** Copy a photo (Ctrl+C, or right-click > Copy image), paste it into the chat and ask
"who's in this?". Claude can't hand the pasted image itself to a local tool, so the tagger reads the same image
from your clipboard. If you saved the photo instead (downloaded it, or took a screenshot), say "the photo I just saved"
and it checks the newest image in Downloads, Screenshots and Desktop.

**From your phone (Claude Code Remote Control).** Take a photo, wait a few minutes, then ask the Remote Control
session "who's in my latest photo?". Your iPhone uploads the photo to iCloud, iCloud for Windows puts it in
the iCloud Photos folder on the PC, and `identify_latest` reads the newest photo there. If the newest photo
arrived more than 10 minutes ago, it says the new one hasn't synced yet instead of answering about an old photo.
Attaching the photo in the Remote Control chat doesn't work for this: the tagger can't read chat attachments.

File paths work too:

- "Enroll Sam using `C:\Users\me\Pictures\sam1.jpg`, `sam2.jpg` and `sam3.jpg` in that folder."
- "Who's in `C:\Users\me\Pictures\2026\beach.jpg`?"
- "Find every photo of Sam in `C:\Users\me\Pictures\Trip`."
- "In `party.jpg`, face 2 is Alex. Enroll that face." (uses `face_index` from the identify result)

Tips for good results:

- Enroll **3 to 5 photos per person**: different angles, lighting, with and without glasses. One photo works, but badly.
- Use clear photos where the face is at least about 100 pixels wide. Tiny faces in the back of a group shot are skipped.
- If someone keeps coming back `not_sure`, enroll 2 or 3 more photos of them from the kind of photo where it fails.

## Phone app (optional, iPhone over Tailscale)

A small web app on the PC that your iPhone opens from its home screen: take or pick a photo, see who's in it,
name new faces, and fix people's saved faces. It needs no App Store install and is never on the public internet.

- `facetagger/webapp.py` (Starlette + uvicorn, already installed with `mcp`) serves `facetagger/web/` on
  `127.0.0.1:8765` only.
- `run_app.pyw` keeps it running with no window: one copy at a time, restarts it after a crash or an update,
  adds itself to the Windows Startup folder, and runs `tailscale serve` so the app is at
  `https://<your-pc>.<your-tailnet>.ts.net/` for your own devices only. The Claude extension starts it when Claude opens.
- Install [Tailscale](https://tailscale.com) on the PC and the iPhone and sign in to both with the same account.
  The app's address is written to `app-status.json` in the install folder. Open it in Safari, then Share > Add to Home Screen.
- The first device to open it sets a 6-digit passcode (stored hashed in `app-settings.json`; delete that file to reset it).
  Five wrong tries lock it for 10 minutes.
- Photos sent from the phone are read in memory and never saved. Naming a face saves its fingerprint and a small face thumbnail.
- Optional Instagram card: if a matched person has a linked handle, `facetagger/igcard.py` opens their public profile
  in a separate, headless Chrome profile you sign in to once from the app ("Connect on my PC"). Playwright is installed
  the first time. It's rate-limited and only ever opens handles you linked to people you enrolled. Instagram may
  flag automated browsing, so use it sparingly.
- Log: `%LOCALAPPDATA%\FaceTagger\app.log`.

## Where your data lives

- Database: `%LOCALAPPDATA%\FaceTagger\faces.db` (SQLite). It holds names and 512-number face fingerprints,
  plus the file path each was enrolled from. After a library scan it also holds a small thumbnail of every face
  found (named or not) so Claude can show you the groups; `forget_library_scan` deletes those.
- Models: `%LOCALAPPDATA%\FaceTagger\models\`.
- To wipe everything, delete the `%LOCALAPPDATA%\FaceTagger` folder.

Face fingerprints are biometric data. Keep this to people who know you're doing it, and delete someone if they ask.

## Tuning (optional)

Set these as `"env"` in the Claude config entry if you need to:

| Variable | Default | Meaning |
| --- | --- | --- |
| `FACETAGGER_MATCH` | 0.45 | Similarity needed for a confident name. Raise it if you see wrong names. |
| `FACETAGGER_MAYBE` | 0.30 | Below this a face is `unknown`. |
| `FACETAGGER_MARGIN` | 0.08 | How far the best person must beat the runner-up. |
| `FACETAGGER_MIN_FACE` | 40 | Smallest face, in pixels, that it will try to identify. |
| `FACETAGGER_PEOPLE` | `Pictures\People` | Where the one-folder-per-person enrollment folders live. |
| `FACETAGGER_WATCH` | (none) | Extra folders for `identify_latest`, separated by `;`. |
| `FACETAGGER_LATEST_MAX_AGE` | 10 | Minutes after which `identify_latest` warns that the newest photo is old. |
| `FACETAGGER_LIBRARY` | `Pictures` | Folders `scan_library` reads, separated by `;`. |
| `FACETAGGER_GROUP_JOIN` | 0.50 | How alike a face must be to join a group. Raise it if groups mix people; lower it if one person splits into many groups. |
| `FACETAGGER_HOME` | `%LOCALAPPDATA%\FaceTagger` | Where the database and models live. |

## Updating

Press **Windows key + R**, paste this and press Enter. It downloads the latest code over your install, keeps your
Python environment and face data, and re-registers the tagger with Claude Desktop and Claude Code:

```
powershell -c "cd $env:TEMP;iwr https://github.com/maxchavesallen-prog/face-tagger/archive/main.zip -UseB -OutFile f.zip;Expand-Archive f.zip f -Force;cp f\face-tagger-main\* ~\face-tagger -R -Force;cd ~\face-tagger;.venv\Scripts\python register_claude.py"
```

Then quit and reopen Claude Desktop (and restart any Claude Code or Remote Control session).

## Design and roadmap

See [docs/DESIGN.md](docs/DESIGN.md) for the design decisions, what's planned next, and Windows install lessons.

## Known limits

- **Siblings, parents and children** can look alike to the model. Expect more `not_sure` there, and enroll more photos.
  Young children's faces also change fast, so re-enroll them every year or so.
- Heavy sunglasses, masks, side profiles and very dark or blurry photos often give `unknown`.
- Scanning runs on the CPU at roughly 0.3 to 1 second per photo, so a 500-photo folder takes a few minutes.
- The face models are InsightFace's `buffalo_l` (SCRFD detector and ArcFace ResNet-50), which are licensed for
  **non-commercial use only**. That's fine for personal use; don't build a product on them.
