# Face Tagger: a private friend face tagger for Claude

A local MCP server that lets Claude recognise the friends and family you enroll, in photos on your own PC.
Face detection and matching run on your CPU. No photo or face data leaves the computer.

**What it does:** you enroll a friend by name with a few photos, and Claude can then say who is in other photos.
**What it won't do:** it only knows people you enrolled by name. It never tries to identify strangers, and it has no web lookup.

## Tools Claude gets

| Tool | What it does |
| --- | --- |
| `enroll_face(name, image_paths, face_index?)` | Save 3 to 5 reference photos of a person. Refuses photos that look like someone else or that are already saved. |
| `identify_clipboard()` | Who's in the image on your clipboard. This is what Claude uses when you paste a photo into the chat. |
| `identify_latest(folder?)` | Who's in the newest image in Downloads, Screenshots or Desktop (or a folder you name). |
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

## Getting phone photos onto the PC

The tagger reads folders on the PC, so your camera roll has to sync there first. Any of these works:
iCloud for Windows (iPhone), OneDrive camera upload, or Google Drive for desktop. Point `scan_folder` at the synced folder.
iPhone HEIC photos are supported. Make sure the files are actually downloaded, not "online only" placeholders.

## Using it

**Paste a photo and ask.** Copy a photo (Ctrl+C, or right-click > Copy image), paste it into the chat and ask
"who's in this?". Claude can't hand the pasted image itself to a local tool, so the tagger reads the same image
from your clipboard. If you saved the photo instead (downloaded it, or took a screenshot), say "the photo I just saved"
and it checks the newest image in Downloads, Screenshots and Desktop.

File paths work too:

- "Enroll Sam using `C:\Users\me\Pictures\sam1.jpg`, `sam2.jpg` and `sam3.jpg` in that folder."
- "Who's in `C:\Users\me\Pictures\2026\beach.jpg`?"
- "Find every photo of Sam in `C:\Users\me\Pictures\Trip`."
- "In `party.jpg`, face 2 is Alex. Enroll that face." (uses `face_index` from the identify result)

Tips for good results:

- Enroll **3 to 5 photos per person**: different angles, lighting, with and without glasses. One photo works, but badly.
- Use clear photos where the face is at least about 100 pixels wide. Tiny faces in the back of a group shot are skipped.
- If someone keeps coming back `not_sure`, enroll 2 or 3 more photos of them from the kind of photo where it fails.

## Where your data lives

- Database: `%LOCALAPPDATA%\FaceTagger\faces.db` (SQLite). It holds names and 512-number face fingerprints,
  plus the file path each was enrolled from. It holds no copies of photos.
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
| `FACETAGGER_WATCH` | (none) | Extra folders for `identify_latest`, separated by `;`. |
| `FACETAGGER_HOME` | `%LOCALAPPDATA%\FaceTagger` | Where the database and models live. |

## Updating

Run this from **Windows key + R**. It downloads the latest code over your install and keeps your Python environment and face data:

```
powershell -c "iwr https://github.com/maxchavesallen-prog/face-tagger/archive/refs/heads/main.zip -OutFile $env:TEMP\ft.zip; Expand-Archive $env:TEMP\ft.zip $env:TEMP\ft -Force; Copy-Item $env:TEMP\ft\face-tagger-main\* ~\face-tagger -Recurse -Force"
```

Then quit and reopen Claude Desktop.

## Design and roadmap

See [docs/DESIGN.md](docs/DESIGN.md) for the design decisions, what's planned next, and Windows install lessons.

## Known limits

- **Siblings, parents and children** can look alike to the model. Expect more `not_sure` there, and enroll more photos.
  Young children's faces also change fast, so re-enroll them every year or so.
- Heavy sunglasses, masks, side profiles and very dark or blurry photos often give `unknown`.
- Scanning runs on the CPU at roughly 0.3 to 1 second per photo, so a 500-photo folder takes a few minutes.
- The face models are InsightFace's `buffalo_l` (SCRFD detector and ArcFace ResNet-50), which are licensed for
  **non-commercial use only**. That's fine for personal use; don't build a product on them.
