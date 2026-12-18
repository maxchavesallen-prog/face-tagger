"""Paths and tunable thresholds. Override any of these with environment variables."""
import os
from pathlib import Path


def _home() -> Path:
    env = os.environ.get("FACETAGGER_HOME")
    if env:
        return Path(env).expanduser()
    base = os.environ.get("LOCALAPPDATA")  # Windows: C:\Users\<you>\AppData\Local
    if base:
        return Path(base) / "FaceTagger"
    return Path.home() / ".facetagger"


HOME = _home()
MODEL_DIR = Path(os.environ.get("FACETAGGER_MODELS", HOME / "models"))
DB_PATH = Path(os.environ.get("FACETAGGER_DB", HOME / "faces.db"))

DET_MODEL = MODEL_DIR / "det_10g.onnx"      # SCRFD face detector
REC_MODEL = MODEL_DIR / "w600k_r50.onnx"    # ArcFace ResNet-50 embedder

# Cosine similarity between ArcFace embeddings. Same person usually scores 0.45-0.8,
# different people usually under 0.25. These defaults favour "not sure" over a wrong name.
MATCH_THRESHOLD = float(os.environ.get("FACETAGGER_MATCH", 0.45))
MAYBE_THRESHOLD = float(os.environ.get("FACETAGGER_MAYBE", 0.30))
# The best person must beat the runner-up by this much, or the answer is "not sure".
MIN_MARGIN = float(os.environ.get("FACETAGGER_MARGIN", 0.08))

DET_SCORE_MIN = float(os.environ.get("FACETAGGER_DET_SCORE", 0.5))
MIN_FACE_PX = int(os.environ.get("FACETAGGER_MIN_FACE", 40))   # smaller faces are too blurry to trust
MAX_SCAN_FILES = int(os.environ.get("FACETAGGER_MAX_SCAN", 500))
# One subfolder per person, named after them, holding a few clear photos of them.
def pictures_dir() -> Path:
    """The real Pictures folder. Windows lets people move it (for example to another drive), so ask
    Windows instead of assuming %USERPROFILE%\\Pictures."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            from uuid import UUID

            class GUID(ctypes.Structure):
                _fields_ = [("data", ctypes.c_ubyte * 16)]
            folder_id = GUID()
            folder_id.data[:] = list(UUID("33E28130-4E1E-4676-835A-98395C3BC3BB").bytes_le)  # FOLDERID_Pictures
            out = ctypes.c_wchar_p()
            fn = ctypes.windll.shell32.SHGetKnownFolderPath
            fn.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
            if fn(ctypes.byref(folder_id), 0, None, ctypes.byref(out)) == 0 and out.value:
                p = Path(out.value)
                ctypes.windll.ole32.CoTaskMemFree(out)
                if p.is_dir():
                    return p
        except Exception:  # noqa: BLE001 - fall back to the usual place
            pass
    return Path.home() / "Pictures"


def icloud_dirs() -> list[Path]:
    """Where iCloud for Windows puts photos. Newer versions use %USERPROFILE%\\iCloudPhotos,
    older ones Pictures\\iCloud Photos."""
    home = Path.home()
    cands = [home / "iCloudPhotos", home / "iCloud Photos", home / "Pictures" / "iCloud Photos",
             pictures_dir() / "iCloud Photos", home / "iCloudDrive" / "iCloud Photos"]
    out: list[Path] = []
    for c in cands:
        if c.is_dir() and c not in out:
            out.append(c)
    return out or [home / "iCloudPhotos"]


PEOPLE_DIR = Path(os.environ.get("FACETAGGER_PEOPLE", pictures_dir() / "People"))
# identify_latest warns when the newest photo arrived longer ago than this (iCloud may not have synced yet).
LATEST_MAX_AGE_MIN = float(os.environ.get("FACETAGGER_LATEST_MAX_AGE", 10))


def latest_folders() -> list[tuple[Path, bool]]:
    """(folder, search subfolders?) pairs that identify_latest looks in.
    FACETAGGER_WATCH adds more folders, separated by ';' (searched with subfolders)."""
    home = Path.home()
    folders = [(d, True) for d in icloud_dirs()]
    folders += [(home / "Downloads", False), (pictures_dir() / "Screenshots", False),
               (home / "OneDrive" / "Pictures" / "Screenshots", False), (home / "Desktop", False)]
    extra = os.environ.get("FACETAGGER_WATCH", "")
    folders += [(Path(p).expanduser(), True) for p in extra.split(";") if p.strip()]
    return folders


def library_folders() -> list[Path]:
    """Folders scan_library goes through, with subfolders. Pictures covers iCloud Photos and
    imported photos; iCloud Photos is added wherever it lives. FACETAGGER_LIBRARY replaces the list (folders separated by ';')."""
    extra = os.environ.get("FACETAGGER_LIBRARY", "")
    if extra.strip():
        return [Path(p).expanduser() for p in extra.split(";") if p.strip()]
    out = [pictures_dir()]
    for d in icloud_dirs():  # iCloud Photos, unless it already sits inside Pictures
        if d.is_dir() and not any(d == o or o in d.parents for o in out):
            out.append(d)
    return out
