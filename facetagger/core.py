"""Enrollment and identification logic, independent of MCP so it can be tested directly."""
from __future__ import annotations

from pathlib import Path

import os
import time

import numpy as np

from . import config
from .engine import IMAGE_EXTS, Face, FaceEngine, load_image, pil_to_bgr
from .store import FaceStore


def _arrival_time(p: Path) -> float:
    """When the file showed up on this PC. iCloud keeps the photo's original modified time,
    so on Windows the creation time (when the sync wrote the file) is what says "newest"."""
    st = p.stat()
    born = getattr(st, "st_birthtime", None)
    if born is None and os.name == "nt":
        born = st.st_ctime
    return max(st.st_mtime, born or 0)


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
            handle = self.store.instagram(names[top_pid])
            if handle:
                out["instagram"] = handle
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
            problem = self._enroll_one(name, faces, face_index, str(Path(p).expanduser()))
            if problem:
                skipped.append({"image": p, "reason": problem})
            else:
                added.append(p)
        return self._enroll_result(name, len(added), skipped)

    def enroll_clipboard(self, name: str, face_index: int | None = None) -> dict:
        name = name.strip()
        if not name:
            raise ValueError("A name is required.")
        img, label = self._clipboard_image()
        _, faces = self.engine.analyze_array(img)
        problem = self._enroll_one(name, faces, face_index, label)
        return self._enroll_result(name, 0 if problem else 1,
                                   [{"image": "clipboard", "reason": problem}] if problem else [])

    def open_people_folder(self, name: str | None = None) -> dict:
        folder = config.PEOPLE_DIR / name.strip() if name and name.strip() else config.PEOPLE_DIR
        folder.mkdir(parents=True, exist_ok=True)
        opened = False
        if os.name == "nt":
            os.startfile(str(folder))  # noqa: S606 - opens File Explorer on the user's own folder
            opened = True
        return {"folder": str(folder), "opened_in_explorer": opened,
                "next": "Drag 3 to 5 clear photos of this person into the folder, then ask to enroll everyone."
                        if name else "Make one folder per person, named after them, with 3 to 5 photos in each."}

    def enroll_folders(self) -> dict:
        root = config.PEOPLE_DIR
        root.mkdir(parents=True, exist_ok=True)
        people, skipped = [], []
        for person_dir in sorted(d for d in root.iterdir() if d.is_dir()):
            name = person_dir.name.strip()
            photos = sorted(p for p in person_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS)
            # single-face photos first, so a group photo can be matched against them
            added = already = 0
            pending = []
            for p in photos:
                if self.store.has_source(str(p)):
                    already += 1; continue
                try:
                    _, faces = self.engine.analyze(p)
                except Exception as e:  # noqa: BLE001
                    skipped.append({"person": name, "photo": p.name, "reason": str(e)}); continue
                pending.append((len([f for f in faces if f.size >= config.MIN_FACE_PX]), p, faces))
            for _, p, faces in sorted(pending, key=lambda t: t[0]):
                problem = self._enroll_one(name, faces, None, str(p))
                if problem:
                    skipped.append({"person": name, "photo": p.name, "reason": problem})
                else:
                    added += 1
            total = len(self.store.person_vectors(name))
            entry = {"name": name, "new_photos_added": added, "already_enrolled": already, "total_reference_faces": total}
            if total < 3:
                entry["tip"] = "Add a few more photos to this person's folder for reliable matches."
            people.append(entry)
        out = {"people_folder": str(root), "people": people, "skipped": skipped}
        if not people:
            out["note"] = ("The People folder is empty. Make one folder per person, named after them, "
                           "with 3 to 5 clear photos each. open_people_folder can create and open it.")
        return out

    def _enroll_one(self, name: str, faces: list[Face], face_index: int | None, source: str) -> str | None:
        """Save one face as a reference for name. Returns the reason it was refused, or None."""
        faces = [f for f in faces if f.size >= config.MIN_FACE_PX]
        if not faces:
            return "No clear face found (too small, blurry or turned away)."
        if face_index is not None:
            if not 0 <= face_index < len(faces):
                return f"face_index {face_index} out of range; {len(faces)} faces found."
            face = faces[face_index]
        elif len(faces) > 1 and len(self.store.person_vectors(name)):
            # a group photo: take the face that clearly looks like this person's saved photos
            own = self.store.person_vectors(name)
            sims = [float((own @ f.embedding).max()) for f in faces]
            best = max(range(len(faces)), key=lambda i: sims[i])
            if sims[best] < config.MATCH_THRESHOLD:
                return f"{len(faces)} faces found and none clearly matches {name}'s saved photos."
            face = faces[best]
        elif len(faces) > 1:
            return (f"{len(faces)} faces found. Use a photo of just this person, or identify the photo first "
                    "and pass face_index (faces are numbered left to right from 0).")
        else:
            face = faces[0]
        problem = self._consistency_problem(name, face)
        if problem:
            return problem
        self.store.add_embedding(name, face.embedding, source, face.det_score)
        return None

    def _enroll_result(self, name: str, added: int, skipped: list) -> dict:
        total = len(self.store.person_vectors(name))
        result = {"name": name, "added": added, "total_reference_faces": total, "skipped": skipped}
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

    def _clipboard_image(self):
        """Return (BGR image, label) for the image on the clipboard: a copied picture or a copied image file."""
        from PIL import Image, ImageGrab
        try:
            data = ImageGrab.grabclipboard()
        except Exception as e:  # noqa: BLE001 - e.g. no clipboard access on this system
            raise RuntimeError(f"Couldn't read the clipboard: {e}") from e
        if isinstance(data, Image.Image):
            return pil_to_bgr(data), "clipboard image"
        if isinstance(data, list):  # a file copied in Explorer
            for f in data:
                if Path(f).suffix.lower() in IMAGE_EXTS:
                    return load_image(f), str(f)
        raise ValueError("There's no image on the clipboard. Copy the photo first (right-click > Copy, "
                         "or Ctrl+C), then ask again. Or use identify_latest for a photo you just saved.")

    def identify_clipboard(self) -> dict:
        img, label = self._clipboard_image()
        img, faces = self.engine.analyze_array(img)
        return self._report(img, faces, {"source": "clipboard", "image": label})

    def identify_latest(self, folder: str | None = None) -> dict:
        folders = [(Path(folder).expanduser(), True)] if folder else config.latest_folders()
        newest = None
        for d, recursive in folders:
            if not d.is_dir():
                continue
            # stat() doesn't download iCloud "online-only" placeholders; only the winner gets opened
            for p in (d.rglob("*") if recursive else d.iterdir()):
                try:
                    if p.suffix.lower() in IMAGE_EXTS and p.is_file():
                        m = _arrival_time(p)
                        if newest is None or m > newest[0]:
                            newest = (m, p)
                except OSError:
                    continue
        if newest is None:
            raise FileNotFoundError("No images found in: " + ", ".join(str(d) for d, _ in folders))
        out = self.identify(str(newest[1]))  # opening an online-only iCloud file downloads it
        out["source"] = "newest saved image"
        age = round((time.time() - newest[0]) / 60, 1)
        out["arrived_minutes_ago"] = age
        if age > config.LATEST_MAX_AGE_MIN:
            out["warning"] = (f"The newest photo arrived {age:g} minutes ago, so a photo taken just now probably "
                              "hasn't synced from iCloud yet. These results are for that older photo.")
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
