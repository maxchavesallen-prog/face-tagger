"""Scan the user's photo library, group faces that look alike, and let the user name the groups.

Flow: scan_library (background) -> next_unnamed_group (largest group, as face thumbnails)
-> name_group / skip_group -> repeat. Naming a group saves its best faces as reference photos
for that person, so identify_* recognise them from then on. Unnamed groups stay unnamed;
nothing here tries to find out who they are.
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from . import config
from .engine import IMAGE_EXTS, Face, FaceEngine, load_image

SCHEMA = """
CREATE TABLE IF NOT EXISTS lib_photos (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    mtime REAL,
    n_faces INTEGER,
    error TEXT,
    scanned_at REAL
);
CREATE TABLE IF NOT EXISTS lib_groups (
    id INTEGER PRIMARY KEY,
    person TEXT COLLATE NOCASE,          -- set when the user names the group
    skipped INTEGER NOT NULL DEFAULT 0,  -- user said "skip" (a stranger, or not now)
    centroid BLOB NOT NULL,              -- running sum of member embeddings
    n INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS lib_faces (
    id INTEGER PRIMARY KEY,
    photo_id INTEGER NOT NULL REFERENCES lib_photos(id) ON DELETE CASCADE,
    group_id INTEGER REFERENCES lib_groups(id),
    box TEXT,
    det_score REAL,
    vec BLOB NOT NULL,
    thumb BLOB
);
CREATE INDEX IF NOT EXISTS idx_libfaces_group ON lib_faces(group_id);
"""

# A face joins a group when it is at least this similar to the group's average face.
GROUP_JOIN = float(os.environ.get("FACETAGGER_GROUP_JOIN", 0.50))
MIN_DET_SCORE = 0.6   # skip blurry or half-visible detections when building groups
REFS_PER_GROUP = 15   # reference faces saved when a group is named

_FILE_ATTRIBUTE_OFFLINE = 0x1000
_FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
_FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000


def _is_online_only(p: Path) -> bool:
    attrs = getattr(p.stat(), "st_file_attributes", 0)
    return bool(attrs & (_FILE_ATTRIBUTE_OFFLINE | _FILE_ATTRIBUTE_RECALL_ON_OPEN
                         | _FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS))


def _free_up(p: Path) -> None:
    """Mark a cloud file as online-only again so Windows can reclaim the space (iCloud, OneDrive)."""
    if os.name != "nt":
        return
    try:
        subprocess.run(["attrib", "-P", "+U", str(p)], capture_output=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:  # noqa: BLE001 - best effort only
        pass


def _thumb(img: np.ndarray, f: Face, size: int = 128) -> bytes:
    """A loose square crop around the face, so a person can recognise who it is."""
    x1, y1, x2, y2 = f.box
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    half = max(x2 - x1, y2 - y1) * 0.8
    h, w = img.shape[:2]
    a, b = int(max(0, cx - half)), int(max(0, cy - half))
    c, d = int(min(w, cx + half)), int(min(h, cy + half))
    crop = cv2.resize(img[b:d, a:c], (size, size), interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


class Library:
    def __init__(self, tagger, db_path: Path = config.DB_PATH):
        self.tagger = tagger
        self.db_path = db_path
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._progress: dict = {"state": "idle"}
        with self._conn() as db:
            db.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        db = sqlite3.connect(str(self.db_path), timeout=30)
        db.execute("PRAGMA foreign_keys = ON")
        return db

    # ---------- scanning ----------
    def start_scan(self, folders: list[str] | None = None) -> dict:
        if self._thread and self._thread.is_alive():
            return {"started": False, **self.status()}
        roots = [Path(f).expanduser() for f in folders] if folders else config.library_folders()
        roots = [r for r in roots if r.is_dir()]
        if not roots:
            raise FileNotFoundError("None of the photo folders exist: " + ", ".join(map(str, config.library_folders())))
        self._progress = {"state": "finding photos", "folders": [str(r) for r in roots], "started_at": time.time()}
        self._thread = threading.Thread(target=self._scan, args=(roots,), daemon=True)
        self._thread.start()
        return {"started": True, "folders": [str(r) for r in roots],
                "note": "Scanning in the background. Call scan_status to see progress; groups can be named "
                        "while it runs, and they fill in as it goes."}

    def status(self) -> dict:
        out = dict(self._progress)
        with self._conn() as db:
            out["photos_scanned_total"] = db.execute("SELECT COUNT(*) FROM lib_photos").fetchone()[0]
            out["faces_found_total"] = db.execute("SELECT COUNT(*) FROM lib_faces").fetchone()[0]
            out["groups_named"] = db.execute("SELECT COUNT(DISTINCT person) FROM lib_groups WHERE person IS NOT NULL").fetchone()[0]
            out["groups_waiting"] = db.execute(
                "SELECT COUNT(*) FROM lib_groups WHERE person IS NULL AND skipped = 0 AND n >= 2").fetchone()[0]
        if "started_at" in out:
            out["elapsed_minutes"] = round((time.time() - out.pop("started_at")) / 60, 1)
        return out

    def _scan(self, roots: list[Path]) -> None:
        try:
            files = []
            for r in roots:
                files += [p for p in r.rglob("*") if p.suffix.lower() in IMAGE_EXTS and p.is_file()]
            files = sorted(set(files))
            db = self._conn()
            done = {row[0]: row[1] for row in db.execute("SELECT path, mtime FROM lib_photos")}
            todo = [p for p in files if done.get(str(p)) != p.stat().st_mtime]
            todo.sort(key=_is_online_only)  # photos already on the PC first: fast, and no downloads
            self._progress.update(state="scanning", photos_total=len(files), photos_to_scan=len(todo), photos_done=0)
            for i, p in enumerate(todo):
                self._scan_one(db, p)
                self._progress["photos_done"] = i + 1
            db.close()
            self._progress["state"] = "finished"
        except Exception as e:  # noqa: BLE001 - surface the failure through scan_status
            self._progress.update(state="failed", error=f"{type(e).__name__}: {e}")

    def _scan_one(self, db: sqlite3.Connection, p: Path) -> None:
        mtime = p.stat().st_mtime
        cloud = _is_online_only(p)
        try:
            img = load_image(p)  # opening an online-only file downloads it
            with self._lock:
                faces = self.tagger.engine.analyze_array(img)[1]
            error = None
        except Exception as e:  # noqa: BLE001
            faces, error = [], str(e)
        finally:
            if cloud:
                _free_up(p)
        faces = [f for f in faces if f.size >= config.MIN_FACE_PX and f.det_score >= MIN_DET_SCORE]
        db.execute("DELETE FROM lib_photos WHERE path = ?", (str(p),))
        pid = db.execute("INSERT INTO lib_photos(path, mtime, n_faces, error, scanned_at) VALUES (?,?,?,?,?)",
                         (str(p), mtime, len(faces), error, time.time())).lastrowid
        for f in faces:
            gid = self._assign_group(db, f.embedding)
            db.execute("INSERT INTO lib_faces(photo_id, group_id, box, det_score, vec, thumb) VALUES (?,?,?,?,?,?)",
                       (pid, gid, ",".join(map(str, f.box)), f.det_score, f.embedding.tobytes(), _thumb(img, f)))
        db.commit()

    def _assign_group(self, db: sqlite3.Connection, vec: np.ndarray) -> int:
        rows = db.execute("SELECT id, centroid FROM lib_groups").fetchall()
        if rows:
            ids = [r[0] for r in rows]
            cents = np.array([np.frombuffer(r[1], dtype=np.float32) for r in rows])
            cents = cents / np.linalg.norm(cents, axis=1, keepdims=True)
            sims = cents @ vec
            best = int(np.argmax(sims))
            if sims[best] >= GROUP_JOIN:
                gid = ids[best]
                c = np.frombuffer(rows[best][1], dtype=np.float32) + vec
                db.execute("UPDATE lib_groups SET centroid = ?, n = n + 1 WHERE id = ?", (c.astype(np.float32).tobytes(), gid))
                return gid
        return db.execute("INSERT INTO lib_groups(centroid, n) VALUES (?, 1)", (vec.astype(np.float32).tobytes(),)).lastrowid

    # ---------- naming ----------
    def next_group(self, min_faces: int = 2) -> tuple[dict, bytes | None]:
        with self._conn() as db:
            row = db.execute(
                "SELECT g.id, COUNT(f.id) AS n, COUNT(DISTINCT f.photo_id) FROM lib_groups g JOIN lib_faces f ON f.group_id = g.id "
                "WHERE g.person IS NULL AND g.skipped = 0 GROUP BY g.id HAVING n >= ? ORDER BY n DESC LIMIT 1",
                (min_faces,)).fetchone()
            if not row:
                return {"group": None, "note": "No unnamed groups left" + (
                    " yet. The scan is still running, so more will appear." if self._progress.get("state") in
                    ("scanning", "finding photos") else ".")}, None
            gid, n_faces, n_photos = row
            montage, sample = self._montage(db, gid)
        info = {"group": gid, "faces": n_faces, "photos": n_photos, "example_photos": sample,
                "ask": "Who is this? Name them, say they're someone already named, or skip."}
        guess = self._guess(gid)
        if guess:
            info["looks_like"] = guess
        return info, montage

    def _montage(self, db: sqlite3.Connection, gid: int, k: int = 8) -> tuple[bytes, list[str]]:
        rows = db.execute("SELECT f.thumb, f.vec, p.path FROM lib_faces f JOIN lib_photos p ON p.id = f.photo_id "
                          "WHERE f.group_id = ? ORDER BY f.det_score DESC", (gid,)).fetchall()
        picks = self._central(rows, k)
        tiles = [cv2.imdecode(np.frombuffer(r[0], np.uint8), cv2.IMREAD_COLOR) for r in picks]
        while len(tiles) % 4 and len(tiles) > 4:
            tiles.append(np.full_like(tiles[0], 255))
        grid = np.vstack([np.hstack(tiles[i:i + 4]) for i in range(0, len(tiles), 4)]) if len(tiles) > 4 else np.hstack(tiles)
        return cv2.imencode(".jpg", grid, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes(), [r[2] for r in picks[:3]]

    @staticmethod
    def _central(rows: list, k: int) -> list:
        """The k faces closest to the group's average face: the clearest examples of who it is."""
        vecs = np.array([np.frombuffer(r[1], dtype=np.float32) for r in rows])
        c = vecs.mean(axis=0)
        order = np.argsort(-(vecs @ (c / np.linalg.norm(c))))
        return [rows[i] for i in order[:k]]

    def _guess(self, gid: int) -> dict | None:
        """If the group looks like someone already named, say so (the user still decides)."""
        with self._conn() as db:
            c = np.frombuffer(db.execute("SELECT centroid FROM lib_groups WHERE id = ?", (gid,)).fetchone()[0], dtype=np.float32)
        m = self.tagger._match(c / np.linalg.norm(c))
        if m.get("best_guess") and m["similarity"] >= config.MAYBE_THRESHOLD:
            return {"name": m["best_guess"], "similarity": m["similarity"]}
        return None

    def name_group(self, gid: int, name: str) -> dict:
        name = name.strip()
        if not name:
            raise ValueError("A name is required.")
        with self._conn() as db:
            if not db.execute("SELECT 1 FROM lib_groups WHERE id = ?", (gid,)).fetchone():
                raise ValueError(f"There is no group {gid}.")
            rows = db.execute("SELECT f.id, f.thumb, f.vec, f.det_score, p.path FROM lib_faces f "
                              "JOIN lib_photos p ON p.id = f.photo_id WHERE f.group_id = ?", (gid,)).fetchall()
            old = db.execute("SELECT person FROM lib_groups WHERE id = ?", (gid,)).fetchone()[0]
            db.execute("UPDATE lib_groups SET person = ?, skipped = 0 WHERE id = ?", (name, gid))
            db.commit()
        if old and old.lower() != name.lower():  # renaming: take this group's faces away from the old name
            self._drop_group_refs(gid)
        elif old:
            return {"group": gid, "name": name, "note": "This group already has that name."}
        existed = self.tagger.store.person_id(name) is not None
        picks = self._central([(r[1], r[2], r) for r in rows], REFS_PER_GROUP)
        for _, vec, r in picks:
            self.tagger.store.add_embedding(name, np.frombuffer(vec, dtype=np.float32), f"group {gid}: {r[4]}", r[3])
        total = len(self.tagger.store.person_vectors(name))
        return {"group": gid, "name": name, "merged_into_existing_person": existed,
                "faces_in_group": len(rows), "reference_faces_now": total}

    def skip_group(self, gid: int) -> dict:
        with self._conn() as db:
            n = db.execute("UPDATE lib_groups SET skipped = 1 WHERE id = ? AND person IS NULL", (gid,)).rowcount
            db.commit()
        if not n:
            raise ValueError(f"Group {gid} doesn't exist or is already named.")
        return {"group": gid, "skipped": True}

    def _drop_group_refs(self, gid: int) -> None:
        st = self.tagger.store
        st.db.execute("DELETE FROM embeddings WHERE source LIKE ?", (f"group {gid}: %",))
        st.db.execute("DELETE FROM people WHERE id NOT IN (SELECT person_id FROM embeddings)")
        st.db.commit()
        st._invalidate()

    def unname_person(self, name: str) -> int:
        """After delete_person: put that person's groups back in the queue as unnamed."""
        with self._conn() as db:
            n = db.execute("UPDATE lib_groups SET person = NULL WHERE person = ?", (name.strip(),)).rowcount
            db.commit()
        return n

    def forget(self) -> dict:
        """Delete everything the library scan stored (named people stay enrolled)."""
        with self._conn() as db:
            n = db.execute("SELECT COUNT(*) FROM lib_faces").fetchone()[0]
            db.executescript("DELETE FROM lib_faces; DELETE FROM lib_groups; DELETE FROM lib_photos;")
            db.commit()
            db.execute("PRAGMA secure_delete = ON")
            db.execute("VACUUM")
        return {"faces_deleted": n}
