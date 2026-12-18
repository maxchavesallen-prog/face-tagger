"""Start the face tagger installed in ~/face-tagger (by install.ps1) with its own Python environment."""
import runpy
import sys
from pathlib import Path

app = Path.home() / "face-tagger"
sys.path.insert(0, str(app))
runpy.run_path(str(app / "run_server.py"), run_name="__main__")
