"""Face Tagger phone app: a small web server on this PC that the user's iPhone opens over Tailscale.

It only listens on 127.0.0.1. `tailscale serve` puts it on the user's private tailnet with HTTPS,
so it is never reachable from the public internet or the local Wi-Fi. A passcode protects it on top.

Photos sent from the phone are read in memory and never written to disk. Only the face
fingerprints the user chooses to save (by naming a face) are kept, with a small face thumbnail.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from . import config, igcard
from .core import FaceTagger
from .engine import Face, pil_to_bgr
from .library import Library

PORT = int(os.environ.get("FACETAGGER_APP_PORT", 8765))
APP_DIR = Path(__file__).resolve().parent
WEB_DIR = APP_DIR / "web"
SETTINGS = Path(os.environ.get("FACETAGGER_APP_SETTINGS", APP_DIR.parent / "app-settings.json"))
COOKIE = "ft_session"
SESSION_DAYS = 90
MAX_UPLOAD = 15 * 1024 * 1024
TOKEN_TTL = 15 * 60  # a face from a photo can be named for 15 minutes, then it is forgotten
_HANDLE = re.compile(r"^[A-Za-z0-9._]{1,30}$")

_lock = threading.RLock()  # one face-engine / database user at a time; it's a one-person app
_tagger: FaceTagger | None = None
_library: Library | None = None
_faces: dict[str, tuple[float, Face, bytes]] = {}  # token -> (expires, face, thumbnail)
_fails: list[float] = []


def tagger() -> FaceTagger:
    global _tagger
    if _tagger is None:
        _tagger = FaceTagger()
        db = _tagger.store.db
        try:
            db.execute("PRAGMA journal_mode=WAL")  # lets Claude's tagger and this app share the database
        except sqlite3.OperationalError:
            pass  # the other program is busy; the default mode works too, just with more waiting
        cols = {r[1] for r in db.execute("PRAGMA table_info(embeddings)")}
        if "thumb" not in cols:
            db.execute("ALTER TABLE embeddings ADD COLUMN thumb BLOB")
        db.commit()
    return _tagger


def library() -> Library:
    global _library
    if _library is None:
        _library = Library(tagger())
    return _library


# ---------- passcode ----------
def _settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text())
    except (OSError, ValueError):
        return {}


def _save_settings(s: dict) -> None:
    SETTINGS.write_text(json.dumps(s, indent=1))


def _hash(pin: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 200_000).hex()


def _sign(s: dict, issued: int) -> str:
    mac = hmac.new(bytes.fromhex(s["secret"]), f"v1.{issued}".encode(), "sha256").hexdigest()
    return f"v1.{issued}.{mac}"


def _authed(req: Request) -> bool:
    s = _settings()
    tok = req.cookies.get(COOKIE, "")
    parts = tok.split(".")
    if "secret" not in s or len(parts) != 3 or not parts[1].isdigit():
        return False
    issued = int(parts[1])
    if issued < s.get("valid_after", 0) or time.time() - issued > SESSION_DAYS * 86400:
        return False
    return hmac.compare_digest(tok, _sign(s, issued))


def _login_response(req: Request, s: dict) -> Response:
    resp = JSONResponse({"ok": True})
    https = req.url.scheme == "https" or req.headers.get("x-forwarded-proto") == "https"
    resp.set_cookie(COOKIE, _sign(s, int(time.time())), max_age=SESSION_DAYS * 86400,
                    httponly=True, samesite="strict", secure=https)
    return resp


def _err(msg: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=code)


def needs_login(fn):
    async def wrapper(req: Request):
        if not _authed(req):
            return _err("Enter your passcode.", 401)
        return await fn(req)
    return wrapper


async def session(req: Request):
    s = _settings()
    return JSONResponse({"setup_needed": "pin_hash" not in s, "signed_in": _authed(req)})


async def setup(req: Request):
    s = _settings()
    if "pin_hash" in s:
        return _err("A passcode is already set.", 403)
    pin = str((await req.json()).get("pin", ""))
    if not re.fullmatch(r"\d{6}", pin):
        return _err("Use 6 digits.")
    s = {"salt": secrets.token_hex(16), "secret": secrets.token_hex(32)}
    s["pin_hash"] = _hash(pin, s["salt"])
    _save_settings(s)
    return _login_response(req, s)


async def login(req: Request):
    now = time.time()
    recent = [t for t in _fails if now - t < 600]
    _fails[:] = recent
    if len(recent) >= 5:
        return _err("Too many wrong tries. Wait 10 minutes.", 429)
    s = _settings()
    pin = str((await req.json()).get("pin", ""))
    if "pin_hash" in s and hmac.compare_digest(_hash(pin, s["salt"]), s["pin_hash"]):
        _fails.clear()
        return _login_response(req, s)
    _fails.append(now)
    return _err("Wrong passcode.", 401)


# ---------- helpers ----------
def _face_thumb(img: np.ndarray, box, size: int = 160) -> bytes:
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    half = max(x2 - x1, y2 - y1) * 0.75
    h, w = img.shape[:2]
    a, b = int(max(0, cx - half)), int(max(0, cy - half))
    c, d = int(min(w, cx + half)), int(min(h, cy + half))
    crop = img[b:d, a:c]
    side = max(crop.shape[:2])
    pad = np.full((side, side, 3), 255, np.uint8)  # keep faces at the edge of a photo square
    oy, ox = (side - crop.shape[0]) // 2, (side - crop.shape[1]) // 2
    pad[oy:oy + crop.shape[0], ox:ox + crop.shape[1]] = crop
    out = cv2.resize(pad, (size, size), interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


def _b64(jpg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpg).decode()


def _forget_old_faces() -> None:
    now = time.time()
    for k in [k for k, v in _faces.items() if v[0] < now]:
        del _faces[k]


def _name_ok(name: str) -> str:
    name = " ".join(str(name or "").split())
    if not name or len(name) > 60:
        raise ValueError("Type a name.")
    return name


def _person_row(db: sqlite3.Connection, name: str):
    return db.execute("SELECT id, name, instagram FROM people WHERE name = ?", (name,)).fetchone()


# ---------- who is this ----------
@needs_login
async def identify(req: Request):
    body = await req.body()
    if not body:
        return _err("No photo received.")
    if len(body) > MAX_UPLOAD:
        return _err("That photo is too big. Try a smaller one.", 413)

    def work():
        from PIL import Image
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError:
            pass
        try:
            with Image.open(io.BytesIO(body)) as im:
                img = pil_to_bgr(im)
        except Exception:  # noqa: BLE001
            raise ValueError("That file isn't a photo the app can read.")
        with _lock:
            t = tagger()
            _, faces = t.engine.analyze_array(img)
            _forget_old_faces()
            out = []
            for i, f in enumerate(faces):
                thumb = _face_thumb(img, f.box)
                e = {"index": i, "box": list(f.box), "thumb": _b64(thumb)}
                if f.size < config.MIN_FACE_PX:
                    e.update(status="too_small")
                else:
                    m = t._match(f.embedding)
                    e.update(status=m["status"], name=m.get("name"), similarity=m.get("similarity"),
                             best_guess=m.get("best_guess"), note=m.get("note"))
                    if m.get("instagram"):
                        e["instagram"] = m["instagram"]
                    tok = secrets.token_urlsafe(12)
                    _faces[tok] = (time.time() + TOKEN_TTL, f, thumb)
                    e["token"] = tok
                out.append(e)
        h, w = img.shape[:2]
        del img  # the photo itself is never saved
        return {"width": w, "height": h, "faces": out}

    from starlette.concurrency import run_in_threadpool
    try:
        return JSONResponse(await run_in_threadpool(work))
    except ValueError as e:
        return _err(str(e))


@needs_login
async def name_face(req: Request):
    data = await req.json()
    try:
        name = _name_ok(data.get("name"))
    except ValueError as e:
        return _err(str(e))
    with _lock:
        _forget_old_faces()
        item = _faces.get(str(data.get("token", "")))
        if not item:
            return _err("That photo has expired. Take it again to name this face.", 410)
        _, face, thumb = item
        t = tagger()
        problem = t._consistency_problem(name, face)
        if problem:
            return _err(problem, 409)
        existed = t.store.person_id(name) is not None
        t.store.add_embedding(name, face.embedding, "phone app " + time.strftime("%Y-%m-%d"), face.det_score)
        t.store.db.execute("UPDATE embeddings SET thumb = ? WHERE id = (SELECT MAX(id) FROM embeddings)", (thumb,))
        t.store.db.commit()
        del _faces[data["token"]]
        total = len(t.store.person_vectors(name))
    return JSONResponse({"name": name, "new_person": not existed, "reference_faces": total})


# ---------- people ----------
_THUMB_SQL = ("COALESCE(e.thumb, (SELECT f.thumb FROM lib_faces f WHERE f.vec = e.vec LIMIT 1))")


@needs_login
async def people(req: Request):
    with _lock:
        t = tagger()
        library()  # make sure the library tables exist
        db = t.store.db
        rows = db.execute(
            "SELECT p.name, p.instagram, COUNT(e.id), "
            "(SELECT e2.id FROM embeddings e2 WHERE e2.person_id = p.id ORDER BY e2.det_score DESC LIMIT 1) "
            "FROM people p LEFT JOIN embeddings e ON e.person_id = p.id GROUP BY p.id ORDER BY p.name COLLATE NOCASE"
        ).fetchall()
        waiting = db.execute("SELECT COUNT(*) FROM (SELECT g.id FROM lib_groups g JOIN lib_faces f ON f.group_id = g.id "
                             "WHERE g.person IS NULL AND g.skipped = 0 GROUP BY g.id HAVING COUNT(f.id) >= 2)").fetchone()[0]
    return JSONResponse({"people": [{"name": n, "instagram": ig, "faces": c,
                                     "thumb": f"/api/thumb/emb/{eid}" if eid else None}
                                    for n, ig, c, eid in rows],
                         "groups_waiting": waiting})


@needs_login
async def person_faces(req: Request):
    name = req.path_params["name"]
    with _lock:
        db = tagger().store.db
        library()
        row = _person_row(db, name)
        if not row:
            return _err(f"Nobody called {name} is saved.", 404)
        ids = [r[0] for r in db.execute("SELECT id FROM embeddings WHERE person_id = ? ORDER BY det_score DESC", (row[0],))]
    return JSONResponse({"name": row[1], "instagram": row[2],
                         "faces": [{"id": i, "thumb": f"/api/thumb/emb/{i}"} for i in ids]})


@needs_login
async def thumb_emb(req: Request):
    with _lock:
        library()
        r = tagger().store.db.execute(f"SELECT {_THUMB_SQL} FROM embeddings e WHERE e.id = ?",
                                      (int(req.path_params["id"]),)).fetchone()
    if not r or not r[0]:
        return FileResponse(WEB_DIR / "noface.svg", headers={"Cache-Control": "private, max-age=86400"})
    return Response(r[0], media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@needs_login
async def thumb_lib(req: Request):
    with _lock:
        r = library()._conn().execute("SELECT thumb FROM lib_faces WHERE id = ?", (int(req.path_params["id"]),)).fetchone()
    if not r or not r[0]:
        return _err("No such face.", 404)
    return Response(r[0], media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@needs_login
async def remove_face(req: Request):
    eid = int(req.path_params["id"])
    with _lock:
        st = tagger().store
        row = st.db.execute("SELECT person_id FROM embeddings WHERE id = ?", (eid,)).fetchone()
        if not row:
            return _err("That face is already gone.", 404)
        n = st.db.execute("SELECT COUNT(*) FROM embeddings WHERE person_id = ?", (row[0],)).fetchone()[0]
        if n <= 1:
            return _err("This is their last saved face. Delete the person instead.", 409)
        st.db.execute("DELETE FROM embeddings WHERE id = ?", (eid,))
        st.db.commit()
        st._invalidate()
    return JSONResponse({"removed": eid, "faces_left": n - 1})


@needs_login
async def rename_person(req: Request):
    old = req.path_params["name"]
    data = await req.json()
    try:
        new = _name_ok(data.get("to"))
    except ValueError as e:
        return _err(str(e))
    with _lock:
        st = tagger().store
        db = st.db
        src = _person_row(db, old)
        if not src:
            return _err(f"Nobody called {old} is saved.", 404)
        dst = _person_row(db, new)
        merged = bool(dst and dst[0] != src[0])
        if merged:
            db.execute("UPDATE embeddings SET person_id = ? WHERE person_id = ?", (dst[0], src[0]))
            if not dst[2] and src[2]:
                db.execute("UPDATE people SET instagram = ? WHERE id = ?", (src[2], dst[0]))
            db.execute("DELETE FROM people WHERE id = ?", (src[0],))
            new = dst[1]
        else:
            db.execute("UPDATE people SET name = ? WHERE id = ?", (new, src[0]))
        db.commit()
        lib = library()._conn()
        lib.execute("UPDATE lib_groups SET person = ? WHERE person = ?", (new, src[1]))
        lib.commit()
        lib.close()
        st._invalidate()
    return JSONResponse({"name": new, "merged": merged})


@needs_login
async def delete_person(req: Request):
    name = req.path_params["name"]
    with _lock:
        n = tagger().store.delete_person(name)
        library().unname_person(name)
    return JSONResponse({"deleted": name, "faces_removed": n})


@needs_login
async def set_instagram(req: Request):
    name = req.path_params["name"]
    h = str((await req.json()).get("handle") or "").strip()
    h = re.sub(r"^(https?://)?(www\.)?instagram\.com/", "", h).strip("/@ ")
    if h and not _HANDLE.match(h):
        return _err("That doesn't look like an Instagram username.")
    with _lock:
        ok = tagger().store.set_instagram(name, h)
    if not ok:
        return _err(f"Nobody called {name} is saved.", 404)
    return JSONResponse({"name": name, "instagram": h or None})


# ---------- naming groups from the photo library ----------
@needs_login
async def next_group(req: Request):
    skip_ids = {int(x) for x in req.query_params.get("after", "").split(",") if x.isdigit()}
    with _lock:
        lib = library()
        db = lib._conn()
        rows = db.execute(
            "SELECT g.id, COUNT(f.id) AS n, COUNT(DISTINCT f.photo_id) FROM lib_groups g JOIN lib_faces f ON f.group_id = g.id "
            "WHERE g.person IS NULL AND g.skipped = 0 GROUP BY g.id HAVING n >= 2 ORDER BY n DESC LIMIT 50").fetchall()
        rows = [r for r in rows if r[0] not in skip_ids]
        if not rows:
            db.close()
            return JSONResponse({"group": None})
        gid, n_faces, n_photos = rows[0]
        faces = db.execute("SELECT f.id, f.thumb, f.vec FROM lib_faces f WHERE f.group_id = ? ORDER BY f.det_score DESC",
                           (gid,)).fetchall()
        db.close()
        picks = lib._central([(r[1], r[2], r[0]) for r in faces], 9)
        guess = lib._guess(gid)
    return JSONResponse({"group": gid, "faces": n_faces, "photos": n_photos,
                         "thumbs": [f"/api/thumb/lib/{p[2]}" for p in picks],
                         "looks_like": guess["name"] if guess else None})


@needs_login
async def name_group(req: Request):
    try:
        name = _name_ok((await req.json()).get("name"))
        with _lock:
            out = library().name_group(int(req.path_params["id"]), name)
    except ValueError as e:
        return _err(str(e))
    return JSONResponse(out)


@needs_login
async def skip_group(req: Request):
    try:
        with _lock:
            out = library().skip_group(int(req.path_params["id"]))
    except ValueError as e:
        return _err(str(e))
    return JSONResponse(out)


# ---------- Instagram card (linked friends only) ----------
@needs_login
async def ig_status(req: Request):
    return JSONResponse(igcard.status())


@needs_login
async def ig_connect(req: Request):
    try:
        return JSONResponse(igcard.connect())
    except RuntimeError as e:
        return _err(str(e), 503)


@needs_login
async def ig_card(req: Request):
    name = req.path_params["name"]
    with _lock:
        handle = tagger().store.instagram(name)
    if not handle:
        return _err(f"{name} has no Instagram linked.", 404)
    from starlette.concurrency import run_in_threadpool
    try:
        return JSONResponse(await run_in_threadpool(igcard.card, handle))
    except RuntimeError as e:
        return _err(str(e), 503)
    except Exception as e:  # noqa: BLE001 - Instagram changed, timed out, etc.
        return _err(f"Couldn't read Instagram just now ({type(e).__name__}).", 502)


# ---------- static files ----------
_STATIC = {"app.js": "text/javascript", "app.css": "text/css", "manifest.webmanifest": "application/manifest+json",
           "icon-180.png": "image/png", "icon-512.png": "image/png", "noface.svg": "image/svg+xml",
           "figtree.woff2": "font/woff2"}


async def index(req: Request):
    return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})


async def static(req: Request):
    name = req.path_params["file"]
    if name not in _STATIC:
        return _err("Not found.", 404)
    return FileResponse(WEB_DIR / name, media_type=_STATIC[name], headers={"Cache-Control": "no-cache"})


async def health(req: Request):
    return JSONResponse({"app": "face-tagger", "ok": True})


routes = [
    Route("/", index),
    Route("/health", health),
    Route("/api/session", session),
    Route("/api/setup", setup, methods=["POST"]),
    Route("/api/login", login, methods=["POST"]),
    Route("/api/identify", identify, methods=["POST"]),
    Route("/api/name-face", name_face, methods=["POST"]),
    Route("/api/people", people),
    Route("/api/people/{name}", person_faces),
    Route("/api/people/{name}", delete_person, methods=["DELETE"]),
    Route("/api/people/{name}/rename", rename_person, methods=["POST"]),
    Route("/api/people/{name}/instagram", set_instagram, methods=["POST"]),
    Route("/api/faces/{id:int}", remove_face, methods=["DELETE"]),
    Route("/api/thumb/emb/{id:int}", thumb_emb),
    Route("/api/thumb/lib/{id:int}", thumb_lib),
    Route("/api/groups/next", next_group),
    Route("/api/groups/{id:int}/name", name_group, methods=["POST"]),
    Route("/api/groups/{id:int}/skip", skip_group, methods=["POST"]),
    Route("/api/ig/status", ig_status),
    Route("/api/ig/connect", ig_connect, methods=["POST"]),
    Route("/api/ig/card/{name}", ig_card),
    Route("/{file}", static),
]


class SecurityHeaders:
    def __init__(self, app_):
        self.app = app_

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send2(msg):
            if msg["type"] == "http.response.start":
                h = list(msg.get("headers", []))
                h += [(b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer"),
                      (b"x-frame-options", b"DENY"),
                      (b"content-security-policy", b"default-src 'self'; img-src 'self' data: blob:; "
                                                   b"style-src 'self'; script-src 'self'; frame-ancestors 'none'")]
                msg["headers"] = h
            await send(msg)
        await self.app(scope, receive, send2)


app = SecurityHeaders(Starlette(routes=routes))


def _watch_for_updates() -> None:
    """Exit when the app's own code changes, so the launcher restarts it with the update."""
    def stamp():
        files = list(APP_DIR.glob("*.py"))
        return {f: f.stat().st_mtime for f in files}
    first = stamp()
    while True:
        time.sleep(3)
        try:
            if stamp() != first:
                os._exit(3)
        except OSError:
            pass


def _share_now() -> None:
    """Ask Tailscale to share the app right away (the launcher otherwise retries on a timer)."""
    try:
        from importlib.machinery import SourceFileLoader
        launcher = SourceFileLoader("run_app", str(APP_DIR.parent / "run_app.pyw")).load_module()
        if launcher._read_status().get("enable_link") or launcher._read_status().get("tailscale") != "running":
            launcher.share_on_tailnet()
    except Exception:  # noqa: BLE001 - the launcher's own timer is the fallback
        pass


def main() -> None:
    import uvicorn
    threading.Thread(target=_watch_for_updates, daemon=True).start()
    threading.Thread(target=lambda: tagger().engine, daemon=True).start()  # load the face models now
    threading.Thread(target=_share_now, daemon=True).start()
    threading.Thread(target=igcard.ensure_installed, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning", access_log=False,
                proxy_headers=True, forwarded_allow_ips="127.0.0.1")


if __name__ == "__main__":
    sys.exit(main())
