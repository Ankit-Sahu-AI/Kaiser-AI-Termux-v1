"""Allow running Kaiser AI via `python -m kaiser`."""

from __future__ import annotations

from kaiser.cli.app import main

if __name__ == "__main__":
    raise SystemExit(main())
