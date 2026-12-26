"""
main.py — Backward-compatible launcher for Kaiser AI v3.0 Multi-Agent Orchestrator.
Preserves `cd agent && python main.py` while delegating to the modular `kaiser` package.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from kaiser.cli.app import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
