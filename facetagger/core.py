"""Enrollment and identification logic, independent of MCP so it can be tested directly."""
from __future__ import annotations

from pathlib import Path

import time

import numpy as np

from . import config
from .engine import IMAGE_EXTS, Face, FaceEngine, pil_to_bgr
from .store import FaceStore


class FaceTagger:
    def __init__(self, engine: FaceEngine | None = None, store: FaceStore | None = None):
        self._engine = engine
        self.store = store or FaceStore()

    @property
    def engine(self) -> FaceEngine:
        if self._engine is None:  # load models lazily so the server starts instantly
            self._engine = FaceEngine()
        return self._engine

    # ---------- matching ----------
    def _match(self, vec: np.ndarray) -> dict:
        pids, vecs, names = self.store.all_vectors()
        if not len(vecs):
            return {"name": None, "status": "unknown", "similarity": 0.0,
                    "note": "Nobody is enrolled yet."}
        sims = vecs @ vec
        best: dict[int, float] = {}
        for pid, s in zip(pids.tolist(), sims.tolist()):
            if s > best.get(pid, -1.0):
                best[pid] = s
        ranked = sorted(best.items(), key=lambda kv: kv[1], reverse=True)
        top_pid, top = ranked[0]
        runner = ranked[1][1] if len(ranked) > 1 else -1.0
        out = {"similarity": round(top, 3), "best_guess": names[top_pid]}
        if top >= config.MATCH_THRESHOLD and top - runner >= config.MIN_MARGIN:
            out.update(name=names[top_pid], status="match")
        elif top >= config.MAYBE_THRESHOLD:
            out.update(name=None, status="not_sure")
            if len(ranked) > 1 and top - runner < config.MIN_MARGIN:
                out["note"] = f"Too close between {names[top_pid]} and {names[ranked[1][0]]}."
        else:
            out.update(name=None, status="unknown")
            del out["best_guess"]
        return out

    # ---------- tools ----------
    def enroll(self, name: str, image_paths: list[str], face_index: int | None = None) -> dict:
        name = name.strip()
        if not name:
            raise ValueError("A name is required.")
        added, skipped = [], []
        for p in image_paths:
            try:
                _, faces = self.engine.analyze(p)
            except Exception as e:  # noqa: BLE001 - report per-file problems back to Claude
                skipped.append({"image": p, "reason": str(e)}); continue
            faces = [f for f in faces if f.size >= config.MIN_FACE_PX]
            if not faces:
                skipped.append({"image": p, "reason": "No clear face found (too small, blurry or turned away)."}); continue
            if face_index is not None:
                if not 0 <= face_index < len(faces):
                    skipped.append({"image": p, "reason": f"face_index {face_index} out of range; {len(faces)} faces found."}); continue
                face = faces[face_index]
            elif len(faces) > 1:
                skipped.append({"image": p, "reason": f"{len(faces)} faces found. Use a photo of just this person, "
                                "or run identify_faces and pass face_index (numbered left to right from 0)."}); continue
            else:
                face = faces[0]

            problem = self._consistency_problem(name, face)
            if problem:
                skipped.append({"image": p, "reason": problem}); continue
            self.store.add_embedding(name, face.embedding, str(Path(p).expanduser()), face.det_score)
            added.append(p)
        total = len(self.store.person_vectors(name))
        result = {"name": name, "added": len(added), "total_reference_faces": total, "skipped": skipped}
        if 0 < total < 3:
            result["tip"] = "Add at least 3 to 5 photos with different angles and lighting for reliable matches."
        return result

    def _consistency_problem(self, name: str, face: Face) -> str | None:
        """Refuse a reference face that looks like someone else, so one wrong photo can't poison a profile."""
        own = self.store.person_vectors(name)
        if len(own):
            sim = float((own @ face.embedding).max())
            if sim > 0.97:
                return f"This photo is already saved for {name}."
            if sim < config.MAYBE_THRESHOLD:
                return (f"This face doesn't look like the photos already saved for {name} "
                        f"(similarity {sim:.2f}). Wrong person or a bad photo?")
        match = self._match(face.embedding)
        if match.get("status") == "match" and match["name"].lower() != name.lower():
            return f"This face already matches {match['name']} (similarity {match['similarity']})."
        return None

    def identify(self, image_path: str) -> dict:
        img, faces = self.engine.analyze(image_path)
        return self._report(img, faces, {"image": image_path})

    def identify_clipboard(self) -> dict:
        from PIL import Image, ImageGrab
        try:
            data = ImageGrab.grabclipboard()
        except Exception as e:  # noqa: BLE001 - e.g. no clipboard access on this system
            raise RuntimeError(f"Couldn't read the clipboard: {e}") from e
        if isinstance(data, Image.Image):
            img, faces = self.engine.analyze_array(pil_to_bgr(data))
            return self._report(img, faces, {"source": "clipboard image"})
        if isinstance(data, list):  # a file copied in Explorer
            for f in data:
                if Path(f).suffix.lower() in IMAGE_EXTS:
                    out = self.identify(str(f))
                    out["source"] = "clipboard file"
                    return out
        raise ValueError("There's no image on the clipboard. Copy the photo first (right-click > Copy, "
                         "or Ctrl+C), then ask again. Or use identify_latest for a photo you just saved.")

    def identify_latest(self, folder: str | None = None) -> dict:
        folders = [Path(folder).expanduser()] if folder else config.latest_folders()
        newest = None
        for d in folders:
            if not d.is_dir():
                continue
            for p in d.iterdir():
                if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
                    m = p.stat().st_mtime
                    if newest is None or m > newest[0]:
                        newest = (m, p)
        if newest is None:
            raise FileNotFoundError("No images found in: " + ", ".join(str(d) for d in folders))
        out = self.identify(str(newest[1]))
        out["source"] = "newest saved image"
        out["saved_minutes_ago"] = round((time.time() - newest[0]) / 60, 1)
        return out

    def _report(self, img, faces: list[Face], meta: dict) -> dict:
        results = []
        for i, f in enumerate(faces):
            entry = {"face_index": i, "box": list(f.box)}
            if f.size < config.MIN_FACE_PX:
                entry.update(name=None, status="too_small", note="Face too small to identify reliably.")
            else:
                entry.update(self._match(f.embedding))
            results.append(entry)
        h, w = img.shape[:2]
        return {**meta, "image_size": [w, h], "faces_found": len(faces), "faces": results}

    def scan_folder(self, folder: str, person: str | None = None, recursive: bool = False,
                    max_files: int | None = None) -> dict:
        root = Path(folder).expanduser()
        if not root.is_dir():
            raise FileNotFoundError(f"No such folder: {root}")
        limit = min(max_files or config.MAX_SCAN_FILES, config.MAX_SCAN_FILES)
        it = root.rglob("*") if recursive else root.glob("*")
        files = sorted(p for p in it if p.is_file() and p.suffix.lower() in IMAGE_EXTS)
        truncated = len(files) > limit
        files = files[:limit]
        if person and self.store.person_id(person) is None:
            raise ValueError(f"{person} is not enrolled.")
        hits, errors = [], []
        for p in files:
            try:
                res = self.identify(str(p))
            except Exception as e:  # noqa: BLE001
                errors.append({"image": str(p), "reason": str(e)}); continue
            names = [f["name"] for f in res["faces"] if f.get("status") == "match"]
            unsure = sum(1 for f in res["faces"] if f.get("status") == "not_sure")
            if person:
                if any(n.lower() == person.lower() for n in names):
                    hits.append({"image": str(p), "people": names})
            elif names or unsure:
                hits.append({"image": str(p), "people": names, "not_sure_faces": unsure})
        out = {"folder": str(root), "images_scanned": len(files), "images_with_matches": hits}
        if truncated:
            out["note"] = f"Stopped after {limit} images. Point at a smaller folder or raise max_files."
        if errors:
            out["errors"] = errors[:20]
        return out
