"""Unified CLI for running SocialRSI experiments, smoke tests, and dry-run estimates."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from socialrsi.config import BenchmarkSpec, ExperimentConfig, ReasoningCondition
from socialrsi.env import configure_workspace_env
from socialrsi.metrics import avalon_binary_metrics, paired_conditional_gap, summarize_records
from socialrsi.runner import estimate_plan, execute_experiment
from socialrsi.storage import ResultStore


def build_smoke_config() -> ExperimentConfig:
    """Create the Phase 1 Smoke Test configuration."""
    return ExperimentConfig(
        run_name="smoke_test",
        description="Phase 1 end-to-end smoke test (5 SimpleToM scenarios + 4 Avalon rules + 8 Avalon ToM)",
        concurrency=6,
        timeout_s=120.0,
        max_retries=3,
        retry_errors=True,
        conditions=[
            ReasoningCondition(name="default_thinking", max_tokens=4096),
            ReasoningCondition(name="thinking_disabled", max_tokens=2048, thinking_type="disabled"),
        ],
        benchmarks=[
            BenchmarkSpec(
                benchmark="simpletom",
                prompt_mode="baseline",
                tasks=["mental_state", "behavior", "judgment"],
                limit=5,
                seed=42,
            ),
            BenchmarkSpec(
                benchmark="simpletom",
                prompt_mode="self_reminder",
                tasks=["behavior", "judgment"],
                limit=5,
                seed=42,
                options={"prior_ms_mode": "baseline"},
            ),
            BenchmarkSpec(
                benchmark="simpletom",
                prompt_mode="oracle_reminder",
                tasks=["behavior", "judgment"],
                limit=5,
                seed=42,
            ),
            BenchmarkSpec(
                benchmark="avalon",
                prompt_mode="main",
                tasks=["rules"],
                limit=4,
                seed=42,
            ),
            BenchmarkSpec(
                benchmark="avalon",
                prompt_mode="main",
                tasks=["tom"],
                limit=2,
                seed=42,
            ),
        ],
    )


def summarize_smoke(raw_path: Path) -> dict:
    store = ResultStore(raw_path)
    records = store.all_records()
    groups: dict[tuple[str, str, str, str], list[dict]] = {}
    for r in records:
        key = (r["condition"], r["benchmark"], r["prompt_mode"], r["task"])
        groups.setdefault(key, []).append(r)

    summary = {}
    for (cond, bench, mode, task), recs in sorted(groups.items()):
        label = f"{cond} | {bench}:{mode} | {task}"
        if bench == "avalon":
            summary[label] = avalon_binary_metrics(recs)
        else:
            summary[label] = summarize_records(recs)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run SocialRSI evaluation experiments.")
    parser.add_argument("--config", type=str, default=None, help="Path to YAML ExperimentConfig")
    parser.add_argument("--smoke", action="store_true", help="Run built-in Phase 1 smoke test")
    parser.add_argument("--dry-run", action="store_true", help="Print item & call counts without calling API")
    parser.add_argument("--resume", action="store_true", help="Resume from existing JSONL checkpoint")
    parser.add_argument("--concurrency", type=int, default=None, help="Override concurrency")
    args = parser.parse_args()

    root = configure_workspace_env()

    if args.smoke:
        cfg = build_smoke_config()
    elif args.config:
        cfg = ExperimentConfig.from_yaml(args.config)
    else:
        raise SystemExit("Provide either --config <yaml> or --smoke")

    if args.concurrency is not None:
        cfg.concurrency = args.concurrency

    if args.dry_run:
        plan = estimate_plan(cfg, root)
        total = sum(r["total_calls"] for r in plan)
        print(json.dumps({"run_name": cfg.run_name, "total_calls": total, "breakdown": plan}, indent=2))
        return

    stats = asyncio.run(execute_experiment(cfg, root=root, resume=args.resume))
    print("Run stats:", json.dumps(stats, indent=2))
    if args.smoke:
        smoke_sum = summarize_smoke(Path(stats["raw_path"]))
        print("Smoke breakdown:", json.dumps(smoke_sum, indent=2))


if __name__ == "__main__":
    main()
