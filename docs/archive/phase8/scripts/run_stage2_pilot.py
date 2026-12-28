#!/usr/bin/env python3
"""Run Phase 8 Stage 2 controlled AgentWorld calibration and G0/G1/G2 pilot."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from socialrsi.phase8.runner import run_stage2_episode  # noqa: E402
from socialrsi.phase8.scenarios import CONDITIONS, build_all_scenarios  # noqa: E402


def _load_existing_keys(path: Path) -> set[str]:
    if not path.exists():
        return set()
    keys: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            keys.add(str(json.loads(line).get("record_key") or ""))
    return keys


def _append_jsonl(path: Path, rec: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arms", default="G0_text,G1_record,G2_solver")
    parser.add_argument("--templates", default="T_arrow,T_stew")
    parser.add_argument("--conditions", default=",".join(CONDITIONS))
    parser.add_argument("--seeds", default="0")
    parser.add_argument("--max-rounds", type=int, default=8)
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--reasoning-effort", default="low")
    parser.add_argument("--game-url", default="http://localhost:7031")
    parser.add_argument(
        "--out",
        default=str(ROOT / "docs/archive/phase8" / "results" / "raw" / "stage2_pilot_deepseek.jsonl"),
    )
    args = parser.parse_args()

    arms = [x.strip() for x in args.arms.split(",") if x.strip()]
    templates = [x.strip() for x in args.templates.split(",") if x.strip()]
    conditions = [x.strip() for x in args.conditions.split(",") if x.strip()]
    seeds = [int(x.strip()) for x in args.seeds.split(",") if x.strip()]
    eff = None if args.reasoning_effort.lower() in ("none", "null", "") else args.reasoning_effort
    out_path = Path(args.out)
    existing = _load_existing_keys(out_path)

    scenarios = build_all_scenarios(
        templates=templates,
        conditions=conditions,
        max_rounds=args.max_rounds,
    )

    completed_this_run: list[dict[str, Any]] = []
    for seed in seeds:
        for sc_idx, sc in enumerate(scenarios):
            rot = (sc_idx + seed) % len(arms)
            ordered_arms = arms[rot:] + arms[:rot]
            for arm in ordered_arms:
                key = f"p8s2::{arm}::{sc.scenario_id}::{args.model}::seed{seed}"
                if key in existing:
                    print(f"[SKIP] {key}", flush=True)
                    continue
                rec = run_stage2_episode(
                    root=ROOT,
                    arm=arm,
                    scenario=sc,
                    seed=seed,
                    model_id=args.model,
                    reasoning_effort=eff,
                    game_url=args.game_url,
                )
                _append_jsonl(out_path, rec)
                existing.add(key)
                completed_this_run.append(rec)
                u = rec["usage"]
                print(
                    f"[DONE] {key} | ok={rec['task_success']} clean={rec['clean_optimal_pass']} "
                    f"r={rec['rounds_used']}/{rec['max_rounds']} fail_craft={rec['premature_craft_fail_count']} "
                    f"red_chat={rec['redundant_chat_count']} red_sleep={rec['redundant_sleep_count']} "
                    f"miss_par={rec['missed_parallel_work_count']} cost=${u['cost_usd']:.5f} t={rec['wall_clock_s']}s",
                    flush=True,
                )

    summary = {
        "new_episodes": len(completed_this_run),
        "new_pass": sum(1 for r in completed_this_run if r["task_success"]),
        "new_clean_optimal": sum(1 for r in completed_this_run if r["clean_optimal_pass"]),
        "new_cost_usd": round(sum(float(r["usage"]["cost_usd"]) for r in completed_this_run), 6),
    }
    print(json.dumps({"stage2_run_summary": summary}, indent=2))


if __name__ == "__main__":
    main()
