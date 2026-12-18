"""Face detection (SCRFD) and embedding (ArcFace) with plain onnxruntime + OpenCV.

No insightface package needed, so nothing has to be compiled on Windows.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

from . import config

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff", ".heic", ".heif"}

# Reference landmark positions for a 112x112 ArcFace crop.
_ARCFACE_DST = np.array(
    [[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
     [41.5493, 92.3655], [70.7299, 92.2041]], dtype=np.float32)


@dataclass
class Face:
    box: tuple[int, int, int, int]  # x1, y1, x2, y2 in original image pixels
    det_score: float
    kps: np.ndarray                 # 5x2 landmarks
    embedding: np.ndarray | None = None

    @property
    def size(self) -> int:
        return min(self.box[2] - self.box[0], self.box[3] - self.box[1])


def pil_to_bgr(im) -> np.ndarray:
    """Convert a PIL image (from a file or the clipboard) to an OpenCV BGR array."""
    from PIL import ImageOps
    im = ImageOps.exif_transpose(im).convert("RGB")
    return cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)


def load_image(path: str | Path) -> np.ndarray:
    """Read an image as BGR, honouring EXIF rotation and non-ASCII Windows paths."""
    path = Path(path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"No such file: {path}")
    try:
        from PIL import Image
        try:
            import pillow_heif  # iPhone HEIC photos
            pillow_heif.register_heif_opener()
        except ImportError:
            pass
        with Image.open(path) as im:
            return pil_to_bgr(im)
    except ImportError:
        pass
    data = np.fromfile(str(path), dtype=np.uint8)  # cv2.imread breaks on non-ASCII paths
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"Could not read image: {path}")
    return img


def _nms(dets: np.ndarray, thresh: float) -> list[int]:
    x1, y1, x2, y2, scores = dets.T
    areas = (x2 - x1 + 1) * (y2 - y1 + 1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        xx1 = np.maximum(x1[i], x1[order[1:]]); yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]]); yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.maximum(0, xx2 - xx1 + 1) * np.maximum(0, yy2 - yy1 + 1)
        ovr = inter / (areas[i] + areas[order[1:]] - inter)
        order = order[np.where(ovr <= thresh)[0] + 1]
    return keep


class FaceEngine:
    def __init__(self, det_path: Path = config.DET_MODEL, rec_path: Path = config.REC_MODEL):
        for p in (det_path, rec_path):
            if not Path(p).is_file():
                raise FileNotFoundError(
                    f"Model file missing: {p}. Run `python download_models.py` first.")
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        providers = ["CPUExecutionProvider"]
        self.det = ort.InferenceSession(str(det_path), opts, providers=providers)
        self.rec = ort.InferenceSession(str(rec_path), opts, providers=providers)
        self.det_input = self.det.get_inputs()[0].name
        self.rec_input = self.rec.get_inputs()[0].name
        self.det_size = 640
        self.strides = (8, 16, 32)
        self.num_anchors = 2
        self._anchor_cache: dict = {}

    # ---------- detection ----------
    def _anchors(self, h: int, w: int, stride: int) -> np.ndarray:
        key = (h, w, stride)
        if key not in self._anchor_cache:
            ys, xs = np.mgrid[:h, :w]
            centers = (np.stack([xs, ys], axis=-1).astype(np.float32) * stride).reshape(-1, 2)
            self._anchor_cache[key] = np.repeat(centers, self.num_anchors, axis=0)
        return self._anchor_cache[key]

    def detect(self, img: np.ndarray, threshold: float = config.DET_SCORE_MIN) -> list[Face]:
        size = self.det_size
        h, w = img.shape[:2]
        if h / w > 1:
            new_h, new_w = size, max(1, int(size * w / h))
        else:
            new_w, new_h = size, max(1, int(size * h / w))
        scale = new_h / h
        canvas = np.zeros((size, size, 3), dtype=np.uint8)
        canvas[:new_h, :new_w] = cv2.resize(img, (new_w, new_h))
        blob = cv2.dnn.blobFromImage(canvas, 1.0 / 128, (size, size), (127.5, 127.5, 127.5), swapRB=True)
        outs = self.det.run(None, {self.det_input: blob})

        fmc = len(self.strides)
        all_boxes, all_scores, all_kps = [], [], []
        for i, stride in enumerate(self.strides):
            scores = outs[i].reshape(-1)
            bbox = outs[i + fmc].reshape(-1, 4) * stride
            kps = outs[i + 2 * fmc].reshape(-1, 10) * stride
            anchors = self._anchors(size // stride, size // stride, stride)
            idx = np.where(scores >= threshold)[0]
            if not idx.size:
                continue
            a = anchors[idx]
            b = bbox[idx]
            boxes = np.stack([a[:, 0] - b[:, 0], a[:, 1] - b[:, 1], a[:, 0] + b[:, 2], a[:, 1] + b[:, 3]], axis=1)
            k = kps[idx].reshape(-1, 5, 2) + a[:, None, :]
            all_boxes.append(boxes); all_scores.append(scores[idx]); all_kps.append(k)
        if not all_boxes:
            return []
        boxes = np.vstack(all_boxes) / scale
        scores = np.concatenate(all_scores)
        kps = np.vstack(all_kps) / scale
        keep = _nms(np.hstack([boxes, scores[:, None]]), 0.4)
        faces = []
        for i in keep:
            x1, y1, x2, y2 = boxes[i]
            box = (max(0, int(x1)), max(0, int(y1)), min(w, int(x2)), min(h, int(y2)))
            faces.append(Face(box=box, det_score=float(scores[i]), kps=kps[i]))
        faces.sort(key=lambda f: (f.box[0], f.box[1]))  # left to right, stable numbering
        return faces

    # ---------- embedding ----------
    def embed(self, img: np.ndarray, faces: list[Face]) -> list[Face]:
        if not faces:
            return faces
        crops = []
        for f in faces:
            m, _ = cv2.estimateAffinePartial2D(f.kps.astype(np.float32), _ARCFACE_DST, method=cv2.LMEDS)
            crops.append(cv2.warpAffine(img, m, (112, 112), borderValue=0.0))
        blob = cv2.dnn.blobFromImages(crops, 1.0 / 127.5, (112, 112), (127.5, 127.5, 127.5), swapRB=True)
        vecs = self.rec.run(None, {self.rec_input: blob})[0]
        vecs = vecs / np.linalg.norm(vecs, axis=1, keepdims=True)
        for f, v in zip(faces, vecs):
            f.embedding = v.astype(np.float32)
        return faces

    def analyze(self, path: str | Path) -> tuple[np.ndarray, list[Face]]:
        return self.analyze_array(load_image(path))

    def analyze_array(self, img: np.ndarray) -> tuple[np.ndarray, list[Face]]:
        faces = self.detect(img)
        return img, self.embed(img, faces)
