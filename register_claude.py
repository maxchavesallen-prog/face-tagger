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


def register_claude_code() -> None:
    """Add the server at user scope for Claude Code too, so Remote Control sessions can use it.
    Same result as `claude mcp add --scope user`, without needing the claude command."""
    path = Path.home() / ".claude.json"
    try:
        cfg = json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
    except (OSError, json.JSONDecodeError) as e:
        print(f"Skipped Claude Code ({path} couldn't be read: {e}). Run instead:")
        print(f'  claude mcp add face-tagger --scope user -- "{ENTRY["command"]}" "{ENTRY["args"][0]}"')
        return
    if path.is_file():
        shutil.copy2(path, path.with_name(".claude.json.bak"))
    cfg.setdefault("mcpServers", {})["face-tagger"] = {"type": "stdio", **ENTRY, "env": {}}
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    print(f"Registered face-tagger for Claude Code in {path}")


def register_desktop() -> None:
    """Write every Claude Desktop config that exists. The Microsoft Store version reads the one in
    its package folder, even when a plain %APPDATA%\\Claude folder is also there."""
    done = 0
    for path in config_paths():
        if not path.parent.is_dir():
            continue
        cfg = {}
        if path.is_file():
            shutil.copy2(path, path.with_suffix(".json.bak"))
            try:
                cfg = json.loads(path.read_text(encoding="utf-8-sig") or "{}")
            except json.JSONDecodeError as e:
                print(f"Skipped {path}: it isn't valid JSON ({e}). Fix it in Settings > Developer > Edit Config.")
                continue
        cfg.setdefault("mcpServers", {})["face-tagger"] = ENTRY
        path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        print(f"Registered face-tagger for Claude Desktop in {path}")
        done += 1
    if not done:
        print("Couldn't find Claude Desktop's config folder. Add this to claude_desktop_config.json yourself:")
        print(json.dumps({"mcpServers": {"face-tagger": ENTRY}}, indent=2))


def self_test() -> None:
    """Start the tagger once, the way Claude will, so a broken install shows up here and not as a
    missing server in Claude."""
    sys.path.insert(0, str(HERE))
    try:
        from facetagger import config
        from facetagger.core import FaceTagger
        t = FaceTagger()
        t.engine  # loads both models
        import facetagger.server  # noqa: F401  (the MCP library imports)
        print(f"Self-test OK: models load, database at {config.DB_PATH}, "
              f"{len(t.store.list_people())} people enrolled.")
    except Exception as e:  # noqa: BLE001
        print(f"SELF-TEST FAILED: {type(e).__name__}: {e}")


def main():
    register_claude_code()
    register_desktop()
    self_test()
    print("Now quit Claude completely (right-click its icon by the clock > Quit) and open it again.")


if __name__ == "__main__":
    main()
