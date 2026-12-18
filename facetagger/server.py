"""MCP server exposing the face tagger to Claude over stdio."""
from __future__ import annotations

import functools

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server
    from mcp.server.fastmcp.exceptions import ToolError

from .core import FaceTagger

INSTRUCTIONS = """\
Local face tagger for the user's own photos. It only recognises people the user has enrolled by
name, and everything stays on this computer.
- When the user pastes or attaches a photo in the chat and asks who is in it, call
  identify_clipboard straight away: the pasted image is normally still on their clipboard.
  If the clipboard is empty, call identify_latest (newest image in Downloads, Screenshots or Desktop).
  Only ask for a file path if both fail. Check that faces_found and the layout match the photo you
  can see; if they don't, say the tool read a different image.
- Only enroll people the user names themselves. Never try to work out who an "unknown" face is
  by other means such as web search.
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


@mcp.tool()
@friendly_errors
def enroll_face(name: str, image_paths: list[str], face_index: int | None = None) -> dict:
    """Save reference photos of a person the user knows, under the name the user gives.

    Pass 3 to 5 photos with different angles and lighting. Each photo should show only this
    person; for a group photo, run identify_faces first and pass the face's face_index.
    Photos that look like a different person than the ones already saved are refused.
    Call again with more photos to improve an existing person.
    """
    return tagger().enroll(name, image_paths, face_index)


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

    Looks in Downloads, Pictures\\Screenshots, OneDrive screenshots and Desktop (plus folders in the
    FACETAGGER_WATCH setting), or only in folder if given. Use it when the user says they just saved,
    downloaded or screenshotted a photo, or when identify_clipboard finds no image.
    The result includes the file path and how many minutes ago it was saved, so you can confirm it's the right one.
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


@mcp.tool()
@friendly_errors
def delete_person(name: str) -> dict:
    """Permanently delete a person and all of their saved face data."""
    n = tagger().store.delete_person(name)
    if n == 0 and tagger().store.person_id(name) is None:
        return {"deleted": False, "note": f"Nobody called {name} is enrolled."}
    return {"deleted": True, "name": name, "reference_faces_removed": n}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
