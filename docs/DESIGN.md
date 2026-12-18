# Design notes and roadmap

## Goal

Ask Claude, in a normal chat, who is in your own photos, for example "photos of me and Sam from last summer".
The tagger is built around search, not around tagging the photo library, because the phone's built-in People album already handles plain grouping.

## Ground rules

- Everything runs locally. No cloud face APIs, and no photo or face data leaves the PC.
- Only your own photo library is indexed.
- Only you name people. No tool ever tries to find out who an unknown face is from outside sources such as web or reverse-image search.
- Face fingerprints are biometric data. `delete_person` really deletes them (SQLite `secure_delete` plus `VACUUM`).

## Current version (v0.1)

- Detection: SCRFD (`det_10g.onnx`). Embeddings: ArcFace ResNet-50 (`w600k_r50.onnx`), both from InsightFace `buffalo_l`,
  run directly with onnxruntime and OpenCV. The `insightface` pip package isn't used, so nothing needs a C++ compiler on Windows.
- Storage: SQLite. Matching is brute-force cosine similarity in numpy. At personal scale (a few hundred reference faces)
  that takes under a millisecond, so there's no vector index.
- Enrollment by reference photos (3 to 5 per person). A photo that looks like a different person, or a duplicate, is refused.
- Results are `match`, `not_sure` (with a best guess), `unknown` or `too_small`. The defaults prefer "not sure" over a wrong name.
- Claude can't pass an image pasted into the chat to a local MCP tool. So `identify_clipboard` reads the same image
  from the Windows clipboard (a pasted image is still there), and `identify_latest` reads the newest saved image.
  The server's instructions tell Claude to try these before asking for a path, and to check that the face count
  matches the photo it can see, in case the clipboard holds a different image.

## Phone flow (Remote Control)

The goal is: take a photo at school, ask from the phone "who is this?", get an answer from the PC.
Images attached in a Claude Code Remote Control chat are not usable for this. Many reports show they are dropped
on the way to the host (Windows hosts included), and when they do arrive they reach the model as an image block,
not as a file a local tool can open. So the photo travels through iCloud instead: iPhone to iCloud to the
`Pictures\iCloud Photos` folder on the PC, and `identify_latest` reads the newest file there (searching subfolders,
reading only file dates so online-only placeholders aren't downloaded). It warns when the newest photo is over
10 minutes old, so a photo that hasn't synced yet doesn't get answered with an older one. On Windows it
ranks files by when they arrived on the PC (creation time), because iCloud keeps the photo's original modified time.
The server is registered with Claude Code at user scope as well as with Claude Desktop, so a Remote Control
session on the PC has the tools.

## Photo source

The photos come from an iPhone camera roll, synced to the PC with iCloud for Windows. Disk space on C: is limited,
so photos stay online-only and the tagger downloads only the files it reads. HEIC is decoded with `pillow-heif`.
`scan_library` downloads each online-only photo once to read its faces, then marks it online-only again
(`attrib -P +U`), so the disk doesn't fill up.

## Planned (not built yet)

1. **Nightly incremental index.** A Windows scheduled task indexes only new files. Claude queries the ready index,
   so no long scans run inside a chat.
2. **Grouping: built (v0.2).** `scan_library` runs in a background thread inside the server and assigns each face
   to the nearest group (cosine similarity to the group's average face, at least 0.50) or starts a new group.
   Claude walks the owner through groups from most to least common (`next_unnamed_group`, `name_group`,
   `skip_group`). Naming saves the 15 faces closest to the group's average as reference faces. Still to do:
   searching unnamed groups, splitting a mixed group, and a nightly scheduled scan instead of an in-chat one.
   Only the owner ever names a group.
3. **Search** by people, date and place. Place comes from EXIF GPS, reverse-geocoded offline to city names. Scene search is deferred.
4. **Results**: small thumbnails of the top matches returned in chat, plus a tool that puts shortcuts to every match
   in a results folder and opens it in Explorer.
5. **Naming and fixing**: a small local web page for bulk naming, merging and splitting groups, plus chat tools for quick fixes.

## Install lessons (Windows)

- onnxruntime has no wheels for 32-bit Python or for brand-new Python releases. pip then says
  `Could not find a version that satisfies the requirement onnxruntime`. The installer now pins Python 3.12 (64-bit)
  and installs it with winget if needed.
- The Microsoft Store build of Claude Desktop keeps its config under
  `%LOCALAPPDATA%\Packages\Claude_*\LocalCache\Roaming\Claude\`, not `%APPDATA%\Claude\`. `register_claude.py` handles both.
- Double-clicking a `.ps1` file opens it in Notepad. Run it with right-click, **Run with PowerShell**, or
  `powershell -ExecutionPolicy Bypass -File .\install.ps1`.
