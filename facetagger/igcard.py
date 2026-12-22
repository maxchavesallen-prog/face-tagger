"""Instagram card for a recognised friend: reads ONE linked profile on demand, in the app's own Chrome profile.

Limits (agreed with the user):
- Only handles the user linked to an enrolled person. Never searches Instagram.
- One profile per request, at most a few per minute. Nothing is written to disk: results live in memory
  for 10 minutes. Chrome's own disk and media caches are turned off for this profile.
- Only what the profile openly shows: name, counts, bio, latest posts with their dates.

The user signs in once, by hand, in a Chrome window the app opens on the PC (connect()). The app never
sees or stores the password; the sign-in lives in that Chrome profile like in any browser.
"""
from __future__ import annotations

import base64
import os
import queue
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import Future
from pathlib import Path

from . import config

PROFILE_DIR = config.HOME / "ig-browser"
CACHE_TTL = 10 * 60
MAX_PER_HOUR = 40
_ARGS = ["--disk-cache-size=1", "--media-cache-size=1", "--no-first-run", "--no-default-browser-check"]

_jobs: "queue.Queue[tuple]" = queue.Queue()
_cache: dict[str, tuple[float, dict]] = {}
_recent: list[float] = []
_state = {"install": "unknown", "connecting": False}
_worker: threading.Thread | None = None


# ---------- install ----------
def _have_playwright() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except ImportError:
        return False


def ensure_installed() -> None:
    """Install the Playwright Python package into this venv once. It drives the Chrome that is already
    installed (channel="chrome"), so no separate browser is downloaded."""
    if _have_playwright():
        _state["install"] = "ready"
        return
    _state["install"] = "installing"
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "playwright"],
                           capture_output=True, text=True, timeout=900,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _state["install"] = "ready" if r.returncode == 0 and _have_playwright() else "failed: " + (r.stderr or r.stdout)[-400:]
    except Exception as e:  # noqa: BLE001
        _state["install"] = f"failed: {e}"


def status() -> dict:
    return {"install": _state["install"], "connecting": _state["connecting"],
            "profile_exists": PROFILE_DIR.is_dir()}


# ---------- the one thread that drives Chrome ----------
def _start_worker() -> None:
    global _worker
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_run, daemon=True)
        _worker.start()


def _run() -> None:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        while True:
            job = _jobs.get()
            kind, fut = job[0], job[-1]
            try:
                if kind == "connect":
                    fut.set_result(_connect(pw))
                elif kind == "fetch":
                    fut.set_result(_fetch(pw, job[1]))
            except Exception as e:  # noqa: BLE001
                fut.set_exception(e)


def _submit(*job) -> Future:
    if _state["install"] != "ready":
        raise RuntimeError("The Instagram helper is still being set up on your PC. Try again in a few minutes.")
    _start_worker()
    fut: Future = Future()
    _jobs.put((*job, fut))
    return fut


def _launch(pw, headless: bool):
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    return pw.chromium.launch_persistent_context(
        str(PROFILE_DIR), channel="chrome", headless=headless, args=_ARGS,
        viewport={"width": 1100, "height": 900}, locale="en-US")


# ---------- sign in once ----------
def connect() -> dict:
    """Open a Chrome window on the PC at Instagram's sign-in page. Returns at once."""
    if _state["connecting"]:
        return {"opened": True, "note": "The sign-in window is already open on your PC."}
    _state["connecting"] = True
    try:
        _submit("connect")
    except Exception:
        _state["connecting"] = False
        raise
    return {"opened": True}


def _connect(pw) -> dict:
    ctx = _launch(pw, headless=False)
    try:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.instagram.com/accounts/login/", wait_until="domcontentloaded")
        deadline = time.time() + 15 * 60
        while time.time() < deadline and ctx.pages:  # wait until the user signs in or closes the window
            if _signed_in(ctx):
                time.sleep(3)  # let Instagram finish saving the sign-in
                break
            time.sleep(2)
        return {"signed_in": _signed_in(ctx)}
    finally:
        _state["connecting"] = False
        try:
            ctx.close()
        except Exception:  # noqa: BLE001
            pass


def _signed_in(ctx) -> bool:
    try:
        return any(c["name"] == "sessionid" and c["value"] for c in ctx.cookies("https://www.instagram.com"))
    except Exception:  # noqa: BLE001
        return False


# ---------- read one profile ----------
def card(handle: str) -> dict:
    now = time.time()
    hit = _cache.get(handle.lower())
    if hit and now - hit[0] < CACHE_TTL:
        return hit[1]
    if _state["connecting"]:
        raise RuntimeError("Finish signing in to Instagram on your PC first.")
    _recent[:] = [t for t in _recent if now - t < 3600]
    if len(_recent) >= MAX_PER_HOUR:
        raise RuntimeError("That's a lot of Instagram lookups this hour. Try again later.")
    _recent.append(now)
    data = _submit("fetch", handle).result(timeout=60)
    for k in [k for k, v in _cache.items() if now - v[0] >= CACHE_TTL]:
        del _cache[k]
    _cache[handle.lower()] = (time.time(), data)
    return data


_READ_JS = r"""
() => {
  const meta = (p) => (document.querySelector(`meta[property="${p}"]`) || {}).content || "";
  const header = document.querySelector("header");
  const lines = header ? header.innerText.split("\n").map(s => s.trim()).filter(Boolean) : [];
  // Story highlights: round covers (canvas or a "highlight" picture) with a title under each.
  const hl = [];
  for (const li of document.querySelectorAll("main li, header li")) {
    if (!li.querySelector('canvas, img[alt*="highlight" i]')) continue;
    const t = li.innerText.trim().split("\n")[0];
    if (t && t.length <= 40 && !hl.includes(t)) hl.push(t);
  }
  const av = header ? [...header.querySelectorAll("img")].map(i => i.currentSrc || i.src).find(Boolean) : "";
  const posts = [];
  for (const a of document.querySelectorAll('main a[href*="/p/"], main a[href*="/reel/"]')) {
    const img = a.querySelector("img");
    if (!img) continue;
    let best = img.currentSrc || img.src;
    if (img.srcset) {
      const c = img.srcset.split(",").map(s => s.trim().split(/\s+/)).map(([u, w]) => [u, parseInt(w) || 0]);
      c.sort((x, y) => y[1] - x[1]);
      const ok = c.find(([, w]) => w <= 720) || c[c.length - 1];
      if (ok) best = ok[0];
    }
    posts.push({src: best, alt: img.alt || "", href: a.getAttribute("href")});
    if (posts.length >= 6) break;
  }
  return {desc: meta("og:description"), title: meta("og:title"), lines, highlights: hl.slice(0, 8), avatar: av, posts,
          url: location.href, login: !!document.querySelector('input[name="password"]'),
          missing: /isn't available|Page Not Found/i.test(document.body.innerText.slice(0, 2000))};
}
"""

_NUM = r"([\d.,]+\s*[KkMm]?)"


def _num(s: str) -> int | None:
    s = s.replace(",", "").strip()
    m = re.fullmatch(r"([\d.]+)\s*([KkMm]?)", s)
    if not m:
        return None
    mult = {"k": 1_000, "m": 1_000_000}.get(m.group(2).lower(), 1)
    return int(float(m.group(1)) * mult)


def _fetch(pw, handle: str) -> dict:
    ctx = _launch(pw, headless=True)
    try:
        if not _signed_in(ctx):
            return {"connect_needed": True}
        page = ctx.new_page()
        page.goto(f"https://www.instagram.com/{handle}/", wait_until="domcontentloaded", timeout=30000)
        try:
            page.wait_for_selector('header, input[name="password"]', timeout=15000)
            page.wait_for_selector('main a[href*="/p/"] img, main a[href*="/reel/"] img', timeout=6000)
        except Exception:  # noqa: BLE001 - private or empty profiles have no posts
            pass
        raw = page.evaluate(_READ_JS)
        if raw["login"]:
            return {"connect_needed": True}
        if raw["missing"]:
            return {"error": "That Instagram account isn't available any more."}

        out: dict = {"handle": handle, "checked": time.strftime("%b %d, %H:%M").replace(" 0", " ")}
        m = re.search(_NUM + r"\s+Followers?,\s*" + _NUM + r"\s+Following,\s*" + _NUM + r"\s+Posts?", raw["desc"])
        if m:
            out.update(followers=_num(m.group(1)), following=_num(m.group(2)), posts=_num(m.group(3)))
        t = re.match(r"(.*?)\s*\(@", raw["title"] or "")
        out["name"] = t.group(1).strip() if t else ""
        out["highlights"] = raw.get("highlights") or []
        out["bio"] = _bio(raw["lines"], handle, out["name"], out["highlights"])

        def grab(url: str) -> str | None:
            if not url or not url.startswith("https://"):
                return None
            try:
                r = ctx.request.get(url, timeout=15000)
                if r.ok and r.headers.get("content-type", "").startswith("image/"):
                    return f"data:{r.headers['content-type'].split(';')[0]};base64," + base64.b64encode(r.body()).decode()
            except Exception:  # noqa: BLE001
                pass
            return None

        out["avatar"] = grab(raw["avatar"])
        posts = []
        for p in raw["posts"][:4]:
            img = grab(p["src"])
            if not img:
                continue
            d = re.search(r"\bon ([A-Z][a-z]+ \d{1,2}, \d{4})", p["alt"])
            posts.append({"img": img, "date": d.group(1) if d else "",
                          "url": "https://www.instagram.com" + (p["href"] or "")})
        out["recent"] = posts
        out["private"] = not posts and bool(out.get("posts"))
        return out
    finally:
        ctx.close()


_SKIP = re.compile(r"^(Follow|Following|Message|Edit profile|View archive|Options|Followed by .*|[\d.,]+[KkMm]? (posts?|followers?|following))$", re.I)


def _bio(lines: list[str], handle: str, name: str, highlights: list[str] = ()) -> str:
    """The bio is the header text left after the handle, name, buttons, counts and highlight titles.
    Bio lines are kept as separate lines, as the friend wrote them."""
    drop = {handle.lower(), name.lower()} | {h.lower() for h in highlights}
    keep = [s for s in lines if s.lower() not in drop and not _SKIP.match(s)]
    return "\n".join(keep)[:260]
