#!/usr/bin/env python3
"""Phase 16 CLI: preview, build-image, offline smoke, explicit run, summary."""
import argparse
import json
from pathlib import Path
import sys
import subprocess

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from socialrsi.phase16 import runner
from socialrsi.phase16.analysis import summarize
from socialrsi.phase16.config import CONDITIONS
from socialrsi.phase16.sandbox import build_library_image


def main():
    p = argparse.ArgumentParser(description=__doc__)
    cmd = p.add_subparsers(dest="command", required=True)
    for name in ("preview", "run"):
        c = cmd.add_parser(name)
        c.add_argument("--stage", choices=("smoke16", "remaining72", "all88"), default="all88")
        c.add_argument("--source-manifest", type=Path)
        c.add_argument("--arms", nargs="+", choices=tuple(CONDITIONS), default=runner.DEFAULT_ARMS)
        c.add_argument("--models", nargs="+", choices=runner.MODELS, default=runner.MODELS[:1])
        c.add_argument("--efforts", nargs="+", choices=runner.EFFORTS, default=runner.EFFORTS[:1])
        c.add_argument("--shuffle-seed", type=int, default=1601)
        c.add_argument("--tool-budget", type=int, choices=runner.TOOL_BUDGETS, default=6,
                       help="Matched per-turn resource envelope; use separate run IDs for different budgets")
        if name == "run":
            c.add_argument("--run-id", required=True)
            c.add_argument("--max-balance-drop", required=True, help="Account drawdown cap in the balance API unit")
            c.add_argument("--max-tokens", type=int, default=None, help="Optional total input + output token cap (default off)")
            c.add_argument("--concurrency", type=int, default=16)
            c.add_argument("--max-concurrency", type=int, default=24)
            c.add_argument("--docker-concurrency", type=int, default=6)
            c.add_argument("--no-progress", action="store_true", help="Disable live stderr progress")
    build = cmd.add_parser("build-image")
    build.add_argument("--variant", choices=("raw", "easy", "both"), default="both")
    smoke = cmd.add_parser("smoke", help="Run fixed synthetic programs in Docker; zero API calls")
    smoke.add_argument("--variant", choices=("raw", "easy", "both"), default="both")
    s = cmd.add_parser("summary")
    s.add_argument("episodes", type=Path)
    args = p.parse_args()
    try:
        if args.command == "build-image":
            data = {}
            if args.variant in ("raw", "both"):
                data["image"] = build_library_image()
            if args.variant in ("easy", "both"):
                data["easy_image"] = build_library_image(easy=True)
        elif args.command == "summary":
            data = summarize(args.episodes)
        elif args.command == "smoke":
            from socialrsi.phase16.smoke import smoke_image, smoke_easy_image
            data = {}
            if args.variant in ("raw", "both"):
                data.update(smoke_image())
            if args.variant in ("easy", "both"):
                data.update(smoke_easy_image())
        else:
            source = runner.ci.load_phase14_manifest(args.source_manifest)
            tasks = runner.plan(source=source, stage=args.stage, arms=args.arms,
                                models=args.models, efforts=args.efforts, shuffle_seed=args.shuffle_seed)
            budget = runner.budget_for_tool_limit(args.tool_budget)
            data = runner.preview(tasks, budget=budget) if args.command == "preview" else runner.execute(
                tasks, run_id=args.run_id, max_balance_drop=args.max_balance_drop, max_tokens=args.max_tokens,
                initial_concurrency=args.concurrency, max_concurrency=args.max_concurrency,
                docker_concurrency=args.docker_concurrency, budget=budget, show_progress=not args.no_progress,
            )
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        p.exit(2, f"Phase 16: {exc}\n")
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    return 1 if data.get("error_count") else 0


if __name__ == "__main__":
    sys.exit(main())
