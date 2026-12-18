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


def latest_folders() -> list[Path]:
    """Folders identify_latest looks in. FACETAGGER_WATCH adds more, separated by ';'."""
    home = Path.home()
    folders = [home / "Downloads", home / "Pictures" / "Screenshots",
               home / "OneDrive" / "Pictures" / "Screenshots", home / "Desktop"]
    extra = os.environ.get("FACETAGGER_WATCH", "")
    folders += [Path(p).expanduser() for p in extra.split(";") if p.strip()]
    return folders
