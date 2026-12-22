"""SQLite storage for enrolled people and their face embeddings.

At personal scale (tens of people, a few hundred reference faces) a brute-force
numpy comparison takes well under a millisecond, so there is no vector index.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import numpy as np

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS embeddings (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    vec BLOB NOT NULL,
    source TEXT,
    det_score REAL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_emb_person ON embeddings(person_id);
"""


class FaceStore:
    def __init__(self, path: Path = config.DB_PATH):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA secure_delete = ON")  # deleted faces are overwritten on disk
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(people)")}
        if "instagram" not in cols:  # added in v0.3
            self.db.execute("ALTER TABLE people ADD COLUMN instagram TEXT")
            self.db.commit()
        self._cache: tuple[np.ndarray, np.ndarray, dict[int, str]] | None = None
        self._seen_version = None

    def _invalidate(self):
        self._cache = None

    def person_id(self, name: str) -> int | None:
        row = self.db.execute("SELECT id FROM people WHERE name = ?", (name.strip(),)).fetchone()
        return row[0] if row else None

    def add_embedding(self, name: str, vec: np.ndarray, source: str, det_score: float) -> None:
        name = name.strip()
        pid = self.person_id(name)
        if pid is None:
            pid = self.db.execute("INSERT INTO people(name, created_at) VALUES (?, ?)",
                                  (name, time.time())).lastrowid
        self.db.execute(
            "INSERT INTO embeddings(person_id, vec, source, det_score, created_at) VALUES (?,?,?,?,?)",
            (pid, vec.astype(np.float32).tobytes(), source, det_score, time.time()))
        self.db.commit()
        self._invalidate()

    def has_source(self, source: str) -> bool:
        return self.db.execute("SELECT 1 FROM embeddings WHERE source = ? LIMIT 1", (source,)).fetchone() is not None

    def person_vectors(self, name: str) -> np.ndarray:
        rows = self.db.execute(
            "SELECT e.vec FROM embeddings e JOIN people p ON p.id = e.person_id WHERE p.name = ?",
            (name.strip(),)).fetchall()
        return np.array([np.frombuffer(r[0], dtype=np.float32) for r in rows]).reshape(-1, 512)

    def all_vectors(self) -> tuple[np.ndarray, np.ndarray, dict[int, str]]:
        # The phone app and Claude's tagger are separate programs sharing this database:
        # data_version changes when the other one saves, so reload instead of using stale faces.
        version = self.db.execute("PRAGMA data_version").fetchone()[0]
        if version != self._seen_version:
            self._seen_version = version
            self._cache = None
        if self._cache is None:
            rows = self.db.execute("SELECT person_id, vec FROM embeddings").fetchall()
            names = dict(self.db.execute("SELECT id, name FROM people").fetchall())
            pids = np.array([r[0] for r in rows], dtype=np.int64)
            vecs = np.array([np.frombuffer(r[1], dtype=np.float32) for r in rows]).reshape(-1, 512)
            self._cache = (pids, vecs, names)
        return self._cache

    def list_people(self) -> list[dict]:
        rows = self.db.execute(
            "SELECT p.name, COUNT(e.id), p.created_at, p.instagram FROM people p "
            "LEFT JOIN embeddings e ON e.person_id = p.id GROUP BY p.id ORDER BY p.name").fetchall()
        out = []
        for n, c, t, ig in rows:
            d = {"name": n, "reference_faces": c,
                 "enrolled": time.strftime("%Y-%m-%d", time.localtime(t))}
            if ig:
                d["instagram"] = ig
            out.append(d)
        return out

    def instagram(self, name: str) -> str | None:
        row = self.db.execute("SELECT instagram FROM people WHERE name = ?", (name.strip(),)).fetchone()
        return row[0] if row and row[0] else None

    def set_instagram(self, name: str, handle: str | None) -> bool:
        cur = self.db.execute("UPDATE people SET instagram = ? WHERE name = ?", (handle or None, name.strip()))
        self.db.commit()
        return cur.rowcount > 0

    def delete_person(self, name: str) -> int:
        pid = self.person_id(name)
        if pid is None:
            return 0
        n = self.db.execute("SELECT COUNT(*) FROM embeddings WHERE person_id = ?", (pid,)).fetchone()[0]
        self.db.execute("DELETE FROM people WHERE id = ?", (pid,))
        self.db.commit()
        self.db.execute("VACUUM")
        self._invalidate()
        return n
