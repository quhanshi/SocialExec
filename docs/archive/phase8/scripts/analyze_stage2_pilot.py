"""Analyze Phase 8 Stage 2 AgentWorld Gate 1 / pilot JSONL results."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[4]
DEFAULT_RAW = ROOT_DIR / "docs/archive/phase8" / "results" / "raw" / "stage2_pilot_deepseek.jsonl"
DEFAULT_OUT = ROOT_DIR / "docs/archive/phase8" / "results" / "analysis_stage2_pilot.json"


def _summarize_bucket(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {"episodes": 0}
    succ = sum(1 for r in rows if r.get("task_success"))
    clean = sum(1 for r in rows if r.get("clean_optimal_pass"))
    fail_craft = sum(int(r.get("premature_craft_fail_count") or 0) for r in rows)
    red_chat = sum(int(r.get("redundant_chat_count") or 0) for r in rows)
    red_sleep = sum(int(r.get("redundant_sleep_count") or 0) for r in rows)
    miss_par = sum(int(r.get("missed_parallel_work_count") or 0) for r in rows)
    empty_craft_args = sum(
        1
        for r in rows
        for rnd in (r.get("rounds") or [])
        if rnd.get("action_name") == "craft_item" and not rnd.get("action_args")
    )
    cost = sum(float((r.get("usage") or {}).get("cost_usd") or 0.0) for r in rows)
    wall = sum(float(r.get("wall_clock_s") or 0.0) for r in rows)
    http_errs = sum(int((r.get("usage") or {}).get("errors") or 0) for r in rows)
    rounds_sum = sum(int(r.get("rounds_used") or 0) for r in rows)
    return {
        "episodes": n,
        "task_success_count": succ,
        "task_success_rate": round(succ / n, 4),
        "clean_optimal_count": clean,
        "clean_optimal_rate": round(clean / n, 4),
        "premature_craft_fail_count": fail_craft,
        "redundant_chat_count": red_chat,
        "redundant_sleep_count": red_sleep,
        "missed_parallel_work_count": miss_par,
        "empty_craft_args_dsml_glitches": empty_craft_args,
        "http_retry_errors": http_errs,
        "rounds_used_mean": round(rounds_sum / n, 2),
        "total_wall_clock_s": round(wall, 2),
        "total_cost_usd": round(cost, 6),
    }


def analyze_file(raw_path: Path) -> dict[str, Any]:
    rows = [
        json.loads(line)
        for line in raw_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    by_arm: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_cond: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_tmpl: dict[str, list[dict[str, Any]]] = defaultdict(list)
    episodes: list[dict[str, Any]] = []

    for r in rows:
        by_arm[r["arm"]].append(r)
        by_cond[f"{r['arm']}::{r['condition_id']}"].append(r)
        by_tmpl[f"{r['arm']}::{r['template_id']}"].append(r)
        empty_args = sum(
            1
            for rnd in (r.get("rounds") or [])
            if rnd.get("action_name") == "craft_item" and not rnd.get("action_args")
        )
        episodes.append(
            {
                "record_key": r["record_key"],
                "arm": r["arm"],
                "scenario_id": r["scenario_id"],
                "template_id": r["template_id"],
                "condition_id": r["condition_id"],
                "seed": r["seed"],
                "task_success": r["task_success"],
                "clean_optimal_pass": r["clean_optimal_pass"],
                "rounds_used": r["rounds_used"],
                "max_rounds": r["max_rounds"],
                "premature_craft_fail_count": r["premature_craft_fail_count"],
                "redundant_chat_count": r["redundant_chat_count"],
                "redundant_sleep_count": r["redundant_sleep_count"],
                "missed_parallel_work_count": r["missed_parallel_work_count"],
                "empty_craft_args_dsml_glitches": empty_args,
                "query_detected_round": r.get("query_detected_round"),
                "wall_clock_s": r.get("wall_clock_s"),
                "usage": r.get("usage"),
            }
        )

    g0_rows = by_arm.get("G0_text", [])
    g0_summary = _summarize_bucket(g0_rows)
    gate1_triggered_stop = (
        g0_summary.get("episodes", 0) >= 8
        and g0_summary.get("clean_optimal_count", 0) >= 7
    )

    return {
        "raw_path": str(raw_path),
        "total_episodes": len(rows),
        "overall": _summarize_bucket(rows),
        "by_arm": {k: _summarize_bucket(v) for k, v in sorted(by_arm.items())},
        "by_arm_and_condition": {k: _summarize_bucket(v) for k, v in sorted(by_cond.items())},
        "by_arm_and_template": {k: _summarize_bucket(v) for k, v in sorted(by_tmpl.items())},
        "gate1_calibration": {
            "status": "STOP_CEILING_SATURATED" if gate1_triggered_stop else "PASS_OR_INCOMPLETE",
            "rule": "Stop if G0_text achieves >= 7/8 clean_optimal with no genuine cognitive discrimination headroom.",
            "g0_task_success": f"{g0_summary.get('task_success_count', 0)}/{g0_summary.get('episodes', 0)}",
            "g0_clean_optimal": f"{g0_summary.get('clean_optimal_count', 0)}/{g0_summary.get('episodes', 0)}",
        },
        "episodes": episodes,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze Stage 2 AgentWorld pilot results.")
    parser.add_argument("--raw", type=Path, default=DEFAULT_RAW)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    report = analyze_file(args.raw)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "episodes"}, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
