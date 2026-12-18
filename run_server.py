"""Entry point for Claude's MCP config: python run_server.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from facetagger.server import main  # noqa: E402

main()
