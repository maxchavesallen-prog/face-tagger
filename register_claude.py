"""Add the face-tagger server to Claude Desktop's config (keeps a .bak copy of the old file)."""
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENTRY = {"command": sys.executable, "args": [str(HERE / "run_server.py")]}


def config_paths() -> list[Path]:
    paths = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        paths.append(Path(appdata) / "Claude" / "claude_desktop_config.json")
    local = os.environ.get("LOCALAPPDATA")
    if local:  # Microsoft Store / MSIX install keeps its config in a package folder
        for pkg in (Path(local) / "Packages").glob("*Claude*"):
            paths.append(pkg / "LocalCache" / "Roaming" / "Claude" / "claude_desktop_config.json")
    if not paths:  # macOS fallback
        paths.append(Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json")
    return paths


def main():
    for path in config_paths():
        if not path.parent.is_dir():
            continue
        cfg = {}
        if path.is_file():
            shutil.copy2(path, path.with_suffix(".json.bak"))
            cfg = json.loads(path.read_text(encoding="utf-8") or "{}")
        cfg.setdefault("mcpServers", {})["face-tagger"] = ENTRY
        path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        print(f"Registered face-tagger in {path}")
        return
    print("Couldn't find Claude Desktop's config folder. Add this to claude_desktop_config.json yourself:")
    print(json.dumps({"mcpServers": {"face-tagger": ENTRY}}, indent=2))


if __name__ == "__main__":
    main()
