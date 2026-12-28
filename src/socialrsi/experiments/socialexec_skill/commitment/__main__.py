"""Local SocialExec plan study. Only 'live' can request GalaxyWave."""
import argparse
from .study import run

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("status", "replay", "live"))
    p.add_argument("stage", choices=("gap", "native"))
    p.add_argument("--until", type=int, help="stop after this many fixed panel positions including prior ones")
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--comparison", action="store_true", help="paired evidence and legal hint comparison")
    options = vars(p.parse_args())
    if options.pop("comparison"):
        from .followup import run
    run(**options)
