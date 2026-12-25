"""Use python -m socialrsi.experiments.socialexec_loop --help from the project root."""
import argparse
from pathlib import Path
from .runner import baseline, live, replay, watch, seal
from .ledger import poll, Halt


def main():
    commands = {"baseline":baseline, "live":live, "replay":replay, "status":watch, "balance":poll, "seal":seal}
    p = argparse.ArgumentParser(description="36 paired native development openings. Only live incurs token charges.")
    p.add_argument("operation",choices=commands)
    p.add_argument("directory",type=Path)
    p.add_argument("--max-usd",type=str,help="must explicitly be 5 to run live, including on resume")
    args = p.parse_args()
    if args.operation=="live" and args.max_usd!="5":
        p.error("live requires --max-usd 5")
    try:
        commands[args.operation](args.directory.resolve())
    except Halt as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
