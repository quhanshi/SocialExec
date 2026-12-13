"""Entrypoint for ``python -m socialrsi``."""
from __future__ import annotations

from socialrsi.experiments.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
