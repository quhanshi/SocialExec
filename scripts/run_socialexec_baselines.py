"""Run or extend the P68 SocialExec baseline panel from the repository root."""
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reports.SocialExec_20261220.p68.run import main


if __name__ == "__main__":
    raise SystemExit(main())
