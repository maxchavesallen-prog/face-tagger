"""MCP server exposing the face tagger to Claude over stdio."""
from __future__ import annotations

import functools
import os
import re

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.server.mcpserver import Image
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server
    from mcp.server.fastmcp.exceptions import ToolError
    from mcp.server.fastmcp import Image

from . import config
from .core import FaceTagger
from .library import Library

INSTRUCTIONS = """\
Local face tagger for the user's own photos. It only recognises people the user has enrolled by
name, and everything stays on this computer.
- "Who's in my latest photo?" and anything about a photo the user just took on their phone:
  call identify_latest. It reads the newest photo synced into the iCloud Photos folder (also
  Downloads, Screenshots, Desktop). Tell them the file name and how many minutes ago it arrived.
  If the result has a warning, lead with it: the photo they mean hasn't synced yet, so don't
  present the older photo's faces as the answer.
- In a Remote Control session from a phone, an attached photo can't be read by these tools (and
  often doesn't arrive at all). Use identify_latest instead.
- When the user pastes a photo into the chat on this computer, call identify_clipboard: the pasted
  image is normally still on their clipboard. If it's empty, try identify_latest, and only ask for
  a file path if both fail. Check that faces_found and the layout match the photo you can see;
  if they don't, say the tool read a different image.
- Never ask the user to type or paste a file path. Enroll people with:
  * enroll_folders: "enroll everyone" / "enroll my People folder". Each subfolder of Pictures\\People is
    one person, named after the folder. Safe to run again; it only adds new photos.
  * open_people_folder(name): creates that person's folder and opens it in File Explorer so the user
    can drag photos in. Use it when they want to add someone.
  * enroll_clipboard(name): when they paste a photo and say "this is Sam".
  Suggest 3 to 5 different photos per person.
- Only enroll people the user names themselves. Never try to work out who an "unknown" face is
  by other means such as web search.
- Naming people from the whole library ("let's name people", "who's in my photos?"): call
  next_unnamed_group straight away. If nothing has been scanned yet it starts the library scan by
  itself (all of Pictures, iCloud Photos included, photos already on the PC first). Do NOT ask the
  user which folders to scan; only pass folders to scan_library if they name one themselves. If no
  group is ready yet, say the scan has started, wait about 30 seconds (check scan_status), and try
  next_unnamed_group again. It returns the most common unnamed face as a grid of thumbnails
  and opens the same picture on the user's screen. Ask "Who's this?" and wait. Then:
  * they give a name -> name_group(group, name). If that name already exists, the group is merged
    into that person; say so.
  * "no idea", "stranger", "skip" -> skip_group(group).
  * the faces in the grid are clearly different people -> say so and let the user decide.
  After each answer, call next_unnamed_group again and keep going until the user stops or no
  groups are left. If "looks_like" is present, you may ask "Is this <name> again?", but the user
  decides. Use scan_status for progress questions.
- Report "not_sure" and "unknown" results honestly. Never upgrade a best_guess to a confident name.
"""

mcp = _Server("face-tagger", instructions=INSTRUCTIONS)
_tagger: FaceTagger | None = None


def friendly_errors(fn):
    """Show Claude the actual problem (missing file, nobody by that name) instead of a stack trace."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except Exception as e:  # noqa: BLE001
            raise ToolError(f"{type(e).__name__}: {e}") from e
    return wrapper


def tagger() -> FaceTagger:
    global _tagger
    if _tagger is None:
        _tagger = FaceTagger()
    return _tagger


_library: Library | None = None


def library() -> Library:
    global _library
    if _library is None:
        _library = Library(tagger())
    return _library


@mcp.tool()
@friendly_errors
def enroll_face(name: str, image_paths: list[str], face_index: int | None = None) -> dict:
    """Save reference photos of a person from file paths. Prefer enroll_folders or enroll_clipboard,
    which need no paths; never ask the user to type a path.

    Pass 3 to 5 photos with different angles and lighting. Each photo should show only this
    person; for a group photo, run identify_faces first and pass the face's face_index.
    Photos that look like a different person than the ones already saved are refused.
    Call again with more photos to improve an existing person.
    """
    return tagger().enroll(name, image_paths, face_index)


@mcp.tool()
@friendly_errors
def enroll_folders() -> dict:
    """Enroll everyone in the user's People folder (Pictures\\People): one subfolder per person,
    named after them, with a few photos of them. No file paths needed.

    Use when the user says "enroll everyone", "enroll my People folder" or has just added photos.
    Safe to run again: photos already enrolled are skipped and only new ones are added.
    """
    return tagger().enroll_folders()


@mcp.tool()
@friendly_errors
def open_people_folder(name: str | None = None) -> dict:
    """Create the People folder (or one person's subfolder, if name is given) and open it in File Explorer,
    so the user can drag photos of that person into it. Then call enroll_folders."""
    return tagger().open_people_folder(name)


@mcp.tool()
@friendly_errors
def enroll_clipboard(name: str, face_index: int | None = None) -> dict:
    """Save the face in the image on the user's clipboard as a reference photo for name.

    Use this when the user pastes a photo into the chat and says who it is ("this is Sam").
    If the photo has several faces, call identify_clipboard first, pick the right face from its
    box (faces are numbered left to right from 0) and pass face_index; confirm with the user if unsure.
    Each call adds one photo; 3 to 5 different photos per person give reliable matches.
    """
    return tagger().enroll_clipboard(name, face_index)


@mcp.tool()
@friendly_errors
def identify_faces(image_path: str) -> dict:
    """Find every face in a photo on this computer and say which enrolled person each one is.

    Each face has a status: "match" (confident), "not_sure" (has a best_guess, do not state
    it as fact), "unknown" (not anyone enrolled) or "too_small". Faces are numbered left to right.
    """
    return tagger().identify(image_path)


@mcp.tool()
@friendly_errors
def identify_clipboard() -> dict:
    """Identify enrolled people in the image currently on the user's clipboard.

    Use this first whenever the user pastes or attaches a photo in the chat and asks who is in it.
    A pasted image is still on the clipboard, so no file path is needed. Also works for an image
    file copied in File Explorer. Results have the same statuses as identify_faces.
    """
    return tagger().identify_clipboard()


@mcp.tool()
@friendly_errors
def identify_latest(folder: str | None = None) -> dict:
    """Identify enrolled people in the newest image the user saved.

    Looks in the iCloud Photos folder, Downloads, Screenshots and Desktop (plus folders in the
    FACETAGGER_WATCH setting), or only in folder if given. Use it when the user asks about a photo
    they just took on their phone (it syncs here through iCloud), or just saved, downloaded or
    screenshotted, or when identify_clipboard finds no image.
    The result includes the file path and arrived_minutes_ago. A warning means the newest photo is older
    than about 10 minutes, so the photo the user just took hasn't synced yet: say so instead of answering.
    """
    return tagger().identify_latest(folder)


@mcp.tool()
@friendly_errors
def scan_folder(folder: str, person: str | None = None, recursive: bool = False,
                max_files: int | None = None) -> dict:
    """Tag a folder of the user's photos: list which enrolled people appear in which images.

    Give person to find only photos of that one person. Scans up to 500 images per call
    (roughly 0.3 to 1 second each on a normal laptop CPU).
    """
    return tagger().scan_folder(folder, person, recursive, max_files)


@mcp.tool()
@friendly_errors
def list_people() -> list[dict]:
    """List everyone enrolled, with how many reference faces each has."""
    return tagger().store.list_people()


_HANDLE = re.compile(r"^[A-Za-z0-9._]{1,30}$")


@mcp.tool()
@friendly_errors
def link_instagram(name: str, handle: str) -> dict:
    """Save (or clear, with handle "") the Instagram account of someone already enrolled.

    Only link an account the user has confirmed is this person, found in the user's own
    Following list. Never search Instagram or the web for someone's account, and never link
    anyone who isn't enrolled. After this, confident matches for the person include "instagram".
    """
    h = handle.strip()
    h = re.sub(r"^(https?://)?(www\.)?instagram\.com/", "", h).strip("/@ ")
    if h and not _HANDLE.match(h):
        raise ValueError(f"{handle!r} doesn't look like an Instagram handle.")
    if not tagger().store.set_instagram(name, h):
        return {"linked": False, "note": f"Nobody called {name} is enrolled."}
    return {"linked": bool(h), "name": name, "instagram": h or None}


@mcp.tool()
@friendly_errors
def delete_person(name: str) -> dict:
    """Permanently delete a person and all of their saved face data."""
    n = tagger().store.delete_person(name)
    library().unname_person(name)
    if n == 0 and tagger().store.person_id(name) is None:
        return {"deleted": False, "note": f"Nobody called {name} is enrolled."}
    return {"deleted": True, "name": name, "reference_faces_removed": n}


@mcp.tool()
@friendly_errors
def scan_library(folders: list[str] | None = None) -> dict:
    """Start scanning the user's photo library in the background (Pictures, which includes iCloud
    Photos, and its subfolders), finding faces and grouping the ones that look alike. Returns at
    once. Safe to call again: photos already scanned are skipped. Online-only iCloud photos are
    downloaded one at a time and freed again after reading, so the disk doesn't fill up."""
    return library().start_scan(folders)


@mcp.tool()
@friendly_errors
def scan_status() -> dict:
    """Progress of the library scan: photos done, faces found, groups named and waiting."""
    return library().status()


@mcp.tool()
@friendly_errors
def next_unnamed_group(show_on_screen: bool = True) -> list:
    """The most common face in the library that has no name yet, as a grid of up to 8 face
    thumbnails, plus how many photos it is in. Ask the user who it is, then call name_group or
    skip_group. show_on_screen also opens the grid on the computer's screen."""
    lib = library()
    st = lib.status()
    started = None
    if st.get("photos_scanned_total", 0) == 0 and st.get("state") == "idle":
        started = lib.start_scan()  # first time: start the scan instead of making the user ask for it
    info, jpg = lib.next_group()
    if started:
        info["scan_started"] = ("The library scan just started. Groups appear as photos are read; "
                                "try again in about 30 seconds.")
    if jpg is None:
        return [info]
    if show_on_screen:
        out = config.HOME / "who_is_this"
        out.mkdir(parents=True, exist_ok=True)
        for old in out.glob("group_*.jpg"):
            try:
                old.unlink()
            except OSError:
                pass
        f = out / f"group_{info['group']}.jpg"
        f.write_bytes(jpg)
        if hasattr(os, "startfile"):
            try:
                os.startfile(f)  # noqa: S606 - opens the picture in the default viewer
                info["opened_on_screen"] = True
            except OSError:
                pass
    return [info, Image(data=jpg, format="jpeg")]


@mcp.tool()
@friendly_errors
def name_group(group: int, name: str) -> dict:
    """Name a face group after the user says who it is. Its clearest faces become reference photos
    for that person. If the name is already enrolled, the group is merged into that person."""
    return library().name_group(group, name)


@mcp.tool()
@friendly_errors
def skip_group(group: int) -> dict:
    """Skip a face group the user doesn't want to name (a stranger). It won't be shown again."""
    return library().skip_group(group)


@mcp.tool()
@friendly_errors
def forget_library_scan() -> dict:
    """Delete everything the library scan stored (all face thumbnails and groups). People who were
    already named stay enrolled. Only when the user asks for it."""
    return library().forget()


def start_phone_app() -> None:
    """Start the phone app in the background if it isn't running (Windows only). It keeps running
    after Claude closes, and from then on also starts with Windows."""
    if os.name != "nt":
        return
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    launcher = root / "run_app.pyw"
    pyw = Path(sys.executable).with_name("pythonw.exe")
    if not launcher.is_file() or not pyw.is_file():
        return
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    for extra in (0x01000000, 0):    # CREATE_BREAKAWAY_FROM_JOB, so closing Claude doesn't stop it
        try:
            subprocess.Popen([str(pyw), str(launcher)], cwd=str(root), creationflags=flags | extra,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             close_fds=True)
            return
        except OSError:
            continue


def main() -> None:
    try:
        start_phone_app()  # the launcher exits by itself if the app is already running
    except Exception:  # noqa: BLE001 - never let this stop Claude's tools from loading
        pass
    mcp.run()


if __name__ == "__main__":
    main()
