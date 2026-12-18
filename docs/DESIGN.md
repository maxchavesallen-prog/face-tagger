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
- Tools take file paths, because Claude can't pass an image pasted into the chat to a local MCP tool.

## Photo source

The photos come from an iPhone camera roll, synced to the PC with iCloud for Windows and set to keep all photos downloaded,
so there are no online-only placeholders. HEIC is decoded with `pillow-heif`.

## Planned (not built yet)

1. **Nightly incremental index.** A Windows scheduled task indexes only new files. Claude queries the ready index,
   so no long scans run inside a chat.
2. **Grouping instead of reference photos.** Cluster all faces into groups, like iPhone People, and the owner names the groups.
   Unnamed groups are kept and are searchable (for example "unknown person 14 is in 30 photos"),
   but only the owner can ever name them.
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
