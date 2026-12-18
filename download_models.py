"""Download the two InsightFace ONNX models this tool needs (one time, about 290 MB download)."""
import hashlib
import io
import sys
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from facetagger import config  # noqa: E402

URL = "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip"
SHA256 = "80ffe37d8a5940d59a7384c201a2a38d4741f2f3c51eef46ebb28218a7b0ca2f"
WANTED = {"det_10g.onnx", "w600k_r50.onnx"}


def main():
    config.MODEL_DIR.mkdir(parents=True, exist_ok=True)
    if all((config.MODEL_DIR / f).is_file() for f in WANTED):
        print(f"Models already in {config.MODEL_DIR}")
        return
    print(f"Downloading {URL} ...")
    with urllib.request.urlopen(URL) as r:
        data = r.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256:
        sys.exit(f"Checksum mismatch ({digest}). Not installing.")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for member in z.namelist():
            name = Path(member).name
            if name in WANTED:
                (config.MODEL_DIR / name).write_bytes(z.read(member))
    print(f"Saved {', '.join(sorted(WANTED))} to {config.MODEL_DIR}")


if __name__ == "__main__":
    main()
