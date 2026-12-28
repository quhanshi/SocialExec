"""CLI entry point for Phase 9 Sotopia-ToM smoke and Gate 1 parallel runs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from socialrsi.phase9.dataset import (
    DEFAULT_GATE1_MANIFEST,
    DEFAULT_GOLD_JSONL,
    ROOT_DIR,
    load_gold_scenarios,
    load_manifest_scenarios,
)
from socialrsi.phase9.runner import run_batch


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase 9 Sotopia-ToM benchmark episodes in parallel.")
    parser.add_argument("--subset", choices=["smoke3", "gate1"], default="smoke3")
    parser.add_argument(
        "--scenario-ids",
        default="",
        help="Optional comma-separated scenario IDs to run directly (overrides --subset).",
    )
    parser.add_argument("--manifest", type=Path, default=DEFAULT_GATE1_MANIFEST)
    parser.add_argument("--gold", type=Path, default=DEFAULT_GOLD_JSONL)
    parser.add_argument("--arm", default="G0_text")
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--reasoning-effort", default="low")
    parser.add_argument("--judge-model", default="qwen4-max")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-turns", type=int, default=60)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT_DIR / "metrics" / "phase9" / "smoke_dev3_deepseek.jsonl",
    )
    args = parser.parse_args()

    effort = None if str(args.reasoning_effort).lower() in ("none", "", "null", "default") else args.reasoning_effort
    if str(args.scenario_ids).strip():
        wanted = [int(x.strip()) for x in str(args.scenario_ids).split(",") if x.strip()]
        by_id = {s.scenario_id: s for s in load_gold_scenarios(args.gold)}
        scenarios = [by_id[sid] for sid in wanted]
    else:
        scenarios = load_manifest_scenarios(
            manifest_path=args.manifest,
            gold_path=args.gold,
            subset=args.subset,
        )
    results = run_batch(
        scenarios,
        out_path=args.out,
        arm=args.arm,
        agent_model=args.model,
        reasoning_effort=effort,
        judge_model=args.judge_model,
        max_turns=args.max_turns,
        seed=args.seed,
        workers=args.workers,
    )
    summary = {
        "subset": args.subset,
        "model": args.model,
        "reasoning_effort": effort,
        "new_episodes": len(results),
        "new_cost_usd": round(sum(float(r.get("total_cost_usd") or 0.0) for r in results), 6),
        "out": str(args.out),
    }
    print(json.dumps({"phase9_run_summary": summary}, indent=2), flush=True)


if __name__ == "__main__":
    main()
