"""V4.2-only prelude for python -m w. All model programs stay in the guest."""
import os
from pathlib import Path
import sys

if sys.argv[1:] in (["promote"], ["trial"]):
    trial = Path("/work/trial.py")
    if not trial.is_file():
        raise SystemExit("No saved trial. Submit your proposed program first.")
    # Run with the same path and digest as the initial test. The host discards
    # these changes unless an explicitly requested promotion succeeds.
    active = Path("/work/auto.py")
    active.write_bytes(trial.read_bytes())
    if sys.argv[1] == "promote":
        trial.unlink()
    os.execv(sys.executable, [sys.executable, str(active)])
