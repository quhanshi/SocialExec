"""Query or pause an experiment independently of its phase."""
import argparse
import json
from pathlib import Path
import time

from socialrsi.runtime.accounting import usage_report, load_prices, reprice_legacy
from socialrsi.runtime.controller import query_progress, query_task, request_pause


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "usage", "pause"):
        command = commands.add_parser(name)
        command.add_argument("run_dir", type=Path)
        if name == "status":
            command.add_argument("--watch", type=float, metavar="SECONDS")
    billing = commands.add_parser("balance", help="Read account balance without a model request")
    billing.add_argument("--config-root", type=Path, default=Path.cwd())
    task = commands.add_parser("task")
    task.add_argument("run_dir", type=Path)
    task.add_argument("record_key")
    repricer = commands.add_parser("reprice")
    repricer.add_argument("run_dir", type=Path)
    repricer.add_argument("--config-root", type=Path, default=Path.cwd())
    repricer.add_argument("--alias", action="append", default=[], metavar="ALIAS=MODEL")
    args = parser.parse_args()
    try:
        if args.command == "balance":
            from socialrsi.env import load_gateway_credentials
            from socialrsi.runtime.billing import load_billing
            credentials, _ = load_gateway_credentials(args.config_root)
            reading=load_billing(args.config_root,credentials).read()
            result={"remaining":str(reading.remaining),"unit":reading.unit,
                    "quota":str(reading.quota) if reading.quota is not None else None,"mode":reading.mode}
        elif args.command == "pause":
            result = request_pause(args.run_dir)
        elif args.command == "usage":
            result = usage_report(args.run_dir)
        elif args.command == "task":
            result = query_task(args.run_dir, args.record_key)
        elif args.command == "reprice":
            aliases = dict(value.split("=", 1) for value in args.alias)
            result = reprice_legacy(args.run_dir, load_prices(args.config_root), aliases)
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
