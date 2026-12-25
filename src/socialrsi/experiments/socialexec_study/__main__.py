"""SocialExec development study. Only live and resume of a live batch can spend money."""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from decimal import Decimal, InvalidOperation

from socialrsi.runtime.storage import run_lock

from . import design, report, runner
from .common import ROOT, require
from .journal import CAP, CAP_CNY, RESERVE, Journal, compatible, manifest

RUNS = ROOT / "runs/socialexec_study"


def run_path(name):
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}", name), "invalid run name")
    path = (RUNS / name).resolve()
    require(path.parent == RUNS.resolve(), "unsafe run directory")
    return path


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    sub = root.add_subparsers(dest="action", required=True)
    sub.add_parser("balance", help="Read DeepSeek /user/balance once without a chat request")
    for action in (
        "preview",
        "scripted",
        "live",
        "pause",
        "resume",
        "status",
        "monitor",
        "report",
        "replay",
        "compare",
    ):
        p = sub.add_parser(action)
        if action in ("preview", "scripted", "live"):
            p.add_argument("suite", choices=design.SUITES)
            p.add_argument("--only", nargs="+", default=[], help="matched development IDs, e.g. D01 D05 D10")
        if action == "preview":
            p.add_argument("--reuse", help="inspect a prior pilot batch for manual screen expansion")
        else:
            p.add_argument("--run", required=True, help="name below runs/socialexec_study")
        if action == "compare":
            p.add_argument("--external", required=True, help="external controls matched to the main batch")
        if action in ("scripted", "live", "resume"):
            p.add_argument("--max-new-requests", type=int, help="pause after this many new attempts")
            p.add_argument("--monitor", action=argparse.BooleanOptionalAction, default=True)
        if action == "resume":
            p.add_argument(
                "--extend-to-screen", action="store_true", help="explicit pilot to screen expansion"
            )
            p.add_argument(
                "--seal-missing",
                action="store_true",
                help="mark interrupted requests missing, keep full charges and never resend",
            )
        if action in ("scripted", "live"):
            p.add_argument(
                "--budget-cny", type=Decimal, default=CAP_CNY, help="CNY cap for the batch, max 20"
            )
            p.add_argument(
                "--budget-usd", type=Decimal, default=CAP, help="whole batch including retries, max 3"
            )
    return root


def preview(args):
    items = design.jobs(args.suite, args.only)
    summary = design.preview(args.suite, items)
    if args.reuse:
        require(args.suite == "screen", "reuse inspection is for screen")
        with Journal(run_path(args.reuse)) as db:
            spec, results = db.get("manifest"), db.results()
            p = spec["protocol"]
            settings = design.protocol(
                "screen",
                p["mode"],
                p["images"],
                p["budget_usd"],
                RESERVE,
                cap_cny=Decimal(p.get("budget_cny", "20")),
            )
            compatible(spec, manifest("screen", args.only, settings, items), extend=True)
            valid = sum(r.get("score") is not None for r in results.values())
            summary.update(
                reusable_if_environment_matches=valid,
                remaining=len(items) - valid,
                completed_without_score=len(results) - valid,
                remaining_to_dispatch=len(items) - len(results),
                original_mode=p["mode"],
                booked_usd=db.billing()["booked_usd"],
            )
    return summary


def operator_status(db):
    status = db.status()
    if status.get("phase") == "running" and time.time() - status.get("updated", 0) > 10:
        # An interrupted process cannot mark the final phase itself. A stale
        # timestamp alone does not prove a crash, e.g. on a slow machine.
        try:
            with run_lock(db.root):
                status = db.status()
                if status.get("phase") == "running":
                    status.update(
                        phase="interrupted",
                        last_active=status.get("active", []),
                        active=[],
                        stop_reason="no_writer",
                    )
        except RuntimeError:
            pass
    return status


def progress(status):
    return {
        k: status.get(k)
        for k in (
            "suite",
            "mode",
            "phase",
            "completed",
            "jobs",
            "active",
            "attempts",
            "in_flight",
            "retries",
            "failed_requests",
            "rate_limits",
            "estimated_cny",
            "held_cny",
            "booked_cny",
            "budget_cny",
            "held_usd",
            "booked_usd",
            "budget_usd",
            "pause_requested",
            "stop_reason",
        )
    }


def main(argv=None):
    args = parser().parse_args(argv)
    if args.action == "live" and args.suite == "hanabi":
        print("Hanabi V1 is archived. For offline V2 use socialrsi.experiments.hanabi_gap validate. "
              "Historical records remain available via status and report.", file=sys.stderr)
        return 2
    try:
        if args.action == "balance":
            from .gateway import Gateway

            result = Gateway.account()
        elif args.action == "preview":
            result = preview(args)
        else:
            root = run_path(args.run)
            if args.action in ("scripted", "live", "resume"):
                options = dict(limit=args.max_new_requests, show=args.monitor)
                if args.action == "resume":
                    result = runner.resume(
                        root, extend=args.extend_to_screen, seal_missing=args.seal_missing, **options
                    )
                else:
                    result = runner.run(
                        root,
                        args.suite,
                        args.action,
                        only=args.only,
                        budget=args.budget_usd,
                        budget_cny=args.budget_cny,
                        **options,
                    )
            elif args.action == "compare":
                result = report.compare_external(root, run_path(args.external))
            elif args.action == "replay":
                from . import replay

                require((root / "study.sqlite3").is_file(), "unknown run")
                data = replay.export(root)
                result = dict(
                    report=str(root / "review_replay.json"),
                    by_group=data["by_group"],
                    missing_or_unfinished=data["missing_or_unfinished"],
                    new_gateway_requests=0,
                )
            elif args.action == "report":
                exported = report.export(root)
                result = dict(
                    report=str(root / "report.md"),
                    metrics=str(root / "report.json"),
                    status=exported["status"],
                )
            else:
                with Journal(root) as db:
                    if args.action == "pause":
                        db.set("pause", True)
                    result = operator_status(db)
                    while args.action == "monitor" and result.get("phase") == "running":
                        print(json.dumps(progress(result), ensure_ascii=False), flush=True)
                        time.sleep(2)
                        result = operator_status(db)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        if (
            result.get("faults")
            or result.get("billing_anomaly")
            or result.get("stop_reason")
            in (
                "gateway_unknown",
                "unreconciled_receipts",
                "gateway_fatal",
                "rate_limited",
                "no_writer",
                "account_balance_exhausted",
            )
        ):
            return 2
        return 0
    except (ValueError, RuntimeError, FileNotFoundError, InvalidOperation) as exc:
        print(f"Study stopped. {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
