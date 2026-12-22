"""Keeps the Face Tagger phone app running on this PC (no window).

Started by Windows at sign-in (a shortcut in the Startup folder, which this script creates) and by
the Face Tagger extension when Claude opens. Only one copy runs. It restarts the app if it crashes
and right after an update. It also asks Tailscale to share the app on your private tailnet.
"""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PORT = int(os.environ.get("FACETAGGER_APP_PORT", 8765))
STATUS = ROOT / "app-status.json"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def log_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "FaceTagger"
    base.mkdir(parents=True, exist_ok=True)
    return base / "app.log"


def log(msg: str) -> None:
    p = log_path()
    try:
        if p.exists() and p.stat().st_size > 1_000_000:
            p.unlink()
        with p.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def _read_status() -> dict:
    try:
        return json.loads(STATUS.read_text())
    except (OSError, ValueError):
        return {}


def write_status(**kw) -> None:
    try:
        old = json.loads(STATUS.read_text())
    except (OSError, ValueError):
        old = {}
    old.update(kw, updated=time.strftime("%Y-%m-%d %H:%M:%S"))
    try:
        STATUS.write_text(json.dumps(old, indent=1))
    except OSError:
        pass


def single_instance():
    """Hold a local port as a lock, so a second launcher exits straight away."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", PORT + 1))
        s.listen(1)
        return s
    except OSError:
        return None


def ensure_startup_shortcut() -> None:
    if os.name != "nt":
        return
    startup = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    vbs = startup / "Face Tagger app.vbs"
    pyw = Path(sys.executable).with_name("pythonw.exe")
    text = ('CreateObject("WScript.Shell").Run """{}"" ""{}""", 0, False\r\n'.format(pyw, Path(__file__).resolve()))
    try:
        if not vbs.exists() or vbs.read_text() != text:
            startup.mkdir(parents=True, exist_ok=True)
            vbs.write_text(text)
            log(f"startup entry written: {vbs}")
        write_status(starts_with_windows=True)
    except OSError as e:
        log(f"couldn't write startup entry: {e}")
        write_status(starts_with_windows=False, startup_error=str(e))


def find_tailscale() -> str | None:
    for p in (Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe",
              Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Tailscale" / "tailscale.exe"):
        if p.is_file():
            return str(p)
    from shutil import which
    return which("tailscale")


_login_proc = None


def start_login(ts: str) -> str | None:
    """Run `tailscale up`, which prints a sign-in link when this PC isn't signed in yet. The link can be
    opened on any device (the phone too). The command keeps waiting in the background until sign-in finishes."""
    global _login_proc
    import re
    import threading
    if _login_proc and _login_proc.poll() is None:
        return None
    _login_proc = subprocess.Popen([ts, "up"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   creationflags=NO_WINDOW)
    found: list[str] = []

    def read():
        for line in _login_proc.stdout:
            m = re.search(r"https://login\.tailscale\.com/\S+", line)
            if m and not found:
                found.append(m.group(0))
    t = threading.Thread(target=read, daemon=True)
    t.start()
    t.join(timeout=30)
    if found:
        log("tailscale sign-in link: " + found[0])
    return found[0] if found else None


def share_on_tailnet() -> None:
    """Run `tailscale serve` so the app is at https://<this-pc>.<tailnet>.ts.net, for your devices only."""
    ts = find_tailscale()
    if not ts:
        write_status(tailscale="not installed")
        return
    try:
        st = json.loads(subprocess.run([ts, "status", "--json"], capture_output=True, text=True, timeout=20,
                                       creationflags=NO_WINDOW).stdout or "{}")
    except Exception as e:  # noqa: BLE001
        write_status(tailscale=f"status failed: {e}")
        return
    state = st.get("BackendState")
    if state != "Running":
        write_status(tailscale=f"not signed in ({state})", auth_url=st.get("AuthURL") or start_login(ts))
        return
    dns = (st.get("Self") or {}).get("DNSName", "").rstrip(".")
    try:
        r = subprocess.run([ts, "serve", "--bg", str(PORT)], capture_output=True, text=True,
                           timeout=30, creationflags=NO_WINDOW)
        out = (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired as e:
        out = ((e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")) + " (timed out)"
    except Exception as e:  # noqa: BLE001
        out = str(e)
    link = next((w for w in out.split() if w.startswith("https://login.tailscale.com")), None)
    write_status(tailscale="running", auth_url=None, app_url=f"https://{dns}/" if dns else None,
                 serve_output=out[-800:], enable_link=link)
    log("tailscale serve: " + out[-300:])


def main() -> None:
    lock = single_instance()
    if lock is None:
        return
    ensure_startup_shortcut()
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and py.with_name("python.exe").is_file():
        py = py.with_name("python.exe")  # the app itself, with its window hidden below
    def tailnet_loop():  # Tailscale may be installed or signed in later, so keep checking
        while True:
            share_on_tailnet()
            st_ = _read_status()
            time.sleep(600 if st_.get("tailscale") == "running" and not st_.get("enable_link") else 60)
    import threading
    threading.Thread(target=tailnet_loop, daemon=True).start()
    while True:
        log("starting app")
        write_status(app="running", port=PORT)
        with log_path().open("a", encoding="utf-8") as errs:
            code = subprocess.call([str(py), "-m", "facetagger.webapp"], cwd=str(ROOT), stdout=errs, stderr=errs,
                                   creationflags=NO_WINDOW)
        if code == 3:
            log("code updated, restarting")
            continue
        log(f"app stopped (exit {code}), restarting in 10 s")
        write_status(app=f"restarting after exit {code}")
        time.sleep(10)


if __name__ == "__main__":
    main()
