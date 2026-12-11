"""Query or pause an experiment independently of its phase."""
import argparse
import json
from pathlib import Path
import time

from socialrsi.runtime.accounting import usage_report
from socialrsi.runtime.controller import query_progress, request_pause


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "usage", "pause"):
        command = commands.add_parser(name)
        command.add_argument("run_dir", type=Path)
        if name == "status":
            command.add_argument("--watch", type=float, metavar="SECONDS")
    args = parser.parse_args()
    try:
        if args.command == "pause":
            result = request_pause(args.run_dir)
        elif args.command == "usage":
            result = usage_report(args.run_dir)
        else:
            while True:
                result = query_progress(args.run_dir)
                print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
                if not args.watch or result["state"] not in ("running","draining","legacy_or_not_started"):
                    return 0
                time.sleep(max(0.5, args.watch))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        parser.exit(2, f"Runtime: {exc}\n")
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
