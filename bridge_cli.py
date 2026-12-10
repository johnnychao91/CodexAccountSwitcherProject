"""Absolute-path entry point for source checkouts, including python -I."""
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from ai_bridge.cli import main

    raise SystemExit(main())
