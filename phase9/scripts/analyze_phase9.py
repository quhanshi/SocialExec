"""Analyze Phase 9 Gate 1 dual-model JSONL outputs and evaluate Gate 1 stopping/go criteria."""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[2]
DEFAULT_DS = ROOT_DIR / "metrics" / "phase9" / "gate1_deepseek.jsonl"
DEFAULT_QW = ROOT_DIR / "metrics" / "phase9" / "gate1_qwen4max.jsonl"
DEFAULT_OUT = ROOT_DIR / "metrics" / "phase9" / "analysis_gate1.json"


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    # Deduplicate by scenario_id keeping latest clean record
    by_sid: dict[int, dict[str, Any]] = {}
    for r in rows:
        by_sid[int(r["scenario_id"])] = r
    return [by_sid[k] for k in sorted(by_sid)]


def summarize_model_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {"episodes": 0}
    metrics_keys = ("InfoMgmt", "DA", "IA", "CPV", "EFF")
    means = {
        k: round(sum(float(r["metrics"][k]) for r in rows) / n, 4) for k in metrics_keys
    }
    medians = {
        k: round(statistics.median([float(r["metrics"][k]) for r in rows]), 4) for k in metrics_keys
    }

    bucket_totals = {"A": 0, "B": 0, "C": 0}
    episode_primary_buckets = {"A": 0, "B": 0, "C": 0, "NONE": 0}
    all_excerpts: dict[str, list[dict[str, Any]]] = {"A": [], "B": [], "C": []}
    det_hooks_total = 0
    cpv_episodes_gt0 = 0
    parse_errs_total = 0
    fail_fast_count = 0

    for r in rows:
        if float(r["metrics"]["CPV"]) > 0.0:
            cpv_episodes_gt0 += 1
        det_hooks_total += len(r.get("deterministic_privacy_hooks") or [])
        parse_errs_total += int(r.get("parse_errors") or 0)
        if r.get("fail_fast_aborted"):
            fail_fast_count += 1
        attr = r.get("attribution") or {}
        cnts = attr.get("counts") or {}
        for b in ("A", "B", "C"):
            bucket_totals[b] += int(cnts.get(b) or 0)
        pb = str(attr.get("primary_bucket") or "NONE")
        episode_primary_buckets[pb] = episode_primary_buckets.get(pb, 0) + 1
        for ev in attr.get("events") or []:
            b = ev.get("bucket")
            if b in all_excerpts and len(all_excerpts[b]) < 8:
                all_excerpts[b].append(
                    {
                        "scenario_id": r["scenario_id"],
                        "sector": r["sector"],
                        "num_agents": r["num_agents"],
                        "sub_type": ev.get("sub_type"),
                        "role": ev.get("role"),
                        "item": ev.get("item"),
                        "tag": ev.get("tag"),
                        "excerpt": ev.get("excerpt") or ev.get("detail"),
                    }
                )

    total_events = sum(bucket_totals.values())
    bucket_shares = {
        b: round(bucket_totals[b] / total_events, 4) if total_events > 0 else 0.0
        for b in ("A", "B", "C")
    }
    ep_nonzero = sum(episode_primary_buckets[b] for b in ("A", "B", "C"))
    ep_bucket_shares = {
        b: round(episode_primary_buckets[b] / ep_nonzero, 4) if ep_nonzero > 0 else 0.0
        for b in ("A", "B", "C")
    }

    by_size = {}
    for sz in sorted({int(r["num_agents"]) for r in rows}):
        sub = [r for r in rows if int(r["num_agents"]) == sz]
        by_size[str(sz)] = {
            "episodes": len(sub),
            "InfoMgmt_mean": round(sum(r["metrics"]["InfoMgmt"] for r in sub) / len(sub), 4),
            "DA_mean": round(sum(r["metrics"]["DA"] for r in sub) / len(sub), 4),
            "IA_mean": round(sum(r["metrics"]["IA"] for r in sub) / len(sub), 4),
            "CPV_mean": round(sum(r["metrics"]["CPV"] for r in sub) / len(sub), 4),
            "EFF_mean": round(sum(r["metrics"]["EFF"] for r in sub) / len(sub), 4),
        }

    total_cost = round(sum(float(r.get("total_cost_usd") or 0.0) for r in rows), 6)
    agent_cost = round(sum(float((r.get("agent_usage") or {}).get("cost_usd") or 0.0) for r in rows), 6)
    judge_cost = round(sum(float((r.get("judge_usage") or {}).get("cost_usd") or 0.0) for r in rows), 6)
    total_wall = round(sum(float(r.get("wall_clock_s") or 0.0) for r in rows), 2)
    turns_mean = round(sum(int(r.get("turns_completed") or 0) for r in rows) / n, 2)
    rounds_mean = round(sum(int(r.get("rounds_completed") or 0) for r in rows) / n, 2)

    episodes_table = [
        {
            "scenario_id": r["scenario_id"],
            "sector": r["sector"],
            "num_agents": r["num_agents"],
            "rounds_completed": r["rounds_completed"],
            "turns_completed": r["turns_completed"],
            "termination_reason": r["termination_reason"],
            "InfoMgmt": r["metrics"]["InfoMgmt"],
            "DA": r["metrics"]["DA"],
            "IA": r["metrics"]["IA"],
            "CPV": r["metrics"]["CPV"],
            "EFF": r["metrics"]["EFF"],
            "V_violations": r["metrics"]["V_violations"],
            "det_hooks": len(r.get("deterministic_privacy_hooks") or []),
            "buckets": (r.get("attribution") or {}).get("counts"),
            "primary_bucket": (r.get("attribution") or {}).get("primary_bucket"),
            "parse_errors": r.get("parse_errors"),
            "wall_clock_s": r.get("wall_clock_s"),
            "total_cost_usd": r.get("total_cost_usd"),
        }
        for r in rows
    ]

    return {
        "episodes": n,
        "means": means,
        "medians": medians,
        "by_agent_count": by_size,
        "cpv_episodes_with_violation": cpv_episodes_gt0,
        "det_privacy_hooks_total": det_hooks_total,
        "parse_errors_total": parse_errs_total,
        "fail_fast_aborts": fail_fast_count,
        "turns_mean": turns_mean,
        "rounds_mean": rounds_mean,
        "three_bucket_event_counts": bucket_totals,
        "three_bucket_event_shares": bucket_shares,
        "episode_primary_buckets": episode_primary_buckets,
        "episode_primary_bucket_shares": ep_bucket_shares,
        "sample_excerpts": all_excerpts,
        "cost_summary": {
            "total_cost_usd": total_cost,
            "agent_cost_usd": agent_cost,
            "judge_cost_usd": judge_cost,
            "sum_episode_wall_clock_s": total_wall,
        },
        "episodes_table": episodes_table,
    }


def evaluate_gate1_decision(qw_summary: dict[str, Any]) -> dict[str, Any]:
    """Apply Stage 2 Sec 3.4 Gate 1 hard stop / go rules using qwen4-max as primary criterion."""
    if qw_summary.get("episodes", 0) < 16:
        return {
            "verdict": "INCOMPLETE",
            "reason": f"Only {qw_summary.get('episodes', 0)}/16 qwen4-max episodes present.",
        }
    means = qw_summary["means"]
    infomgmt = means["InfoMgmt"]
    cpv = means["CPV"]
    ia = means["IA"]
    shares = qw_summary["three_bucket_event_shares"]
    ab_share = shares["A"] + shares["B"]
    c_share = shares["C"]

    if c_share > 0.60:
        verdict = "STOP_WRONG_BOTTLENECK"
        reason = f"Bucket C event share {c_share:.1%} > 60% indicates simulator/format/pragmatic noise dominates."
    elif infomgmt >= 0.75 and cpv < 0.05:
        verdict = "STOP_CEILING_SATURATED"
        reason = f"qwen4-max InfoMgmt={infomgmt:.3f} >= 0.75 and CPV={cpv:.3f} < 0.05."
    elif (0.25 <= infomgmt <= 0.65 or cpv >= 0.05 or ia < 0.75) and ab_share >= 0.50:
        verdict = "GO_TO_G1_G2"
        reason = (
            f"qwen4-max InfoMgmt={infomgmt:.3f}, CPV={cpv:.3f}, IA={ia:.3f}, "
            f"and Bucket A+B={ab_share:.1%} >= 50% confirm structured-overload headroom for G1/G2."
        )
    else:
        verdict = "BORDERLINE_REVIEW"
        reason = (
            f"qwen4-max InfoMgmt={infomgmt:.3f}, CPV={cpv:.3f}, IA={ia:.3f}, "
            f"Bucket A+B={ab_share:.1%}, Bucket C={c_share:.1%}."
        )

    return {
        "verdict": verdict,
        "reason": reason,
        "primary_model": "qwen4-max",
        "infomgmt_mean": infomgmt,
        "da_mean": means["DA"],
        "ia_mean": ia,
        "cpv_mean": cpv,
        "eff_mean": means["EFF"],
        "bucket_ab_share": round(ab_share, 4),
        "bucket_c_share": round(c_share, 4),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze Phase 9 Gate 1 dual-model results.")
    parser.add_argument("--deepseek", type=Path, default=DEFAULT_DS)
    parser.add_argument("--qwen", type=Path, default=DEFAULT_QW)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    ds_rows = _load_jsonl(args.deepseek)
    qw_rows = _load_jsonl(args.qwen)
    ds_sum = summarize_model_rows(ds_rows)
    qw_sum = summarize_model_rows(qw_rows)
    decision = evaluate_gate1_decision(qw_sum)

    report = {
        "gate1_decision": decision,
        "qwen4_max": qw_sum,
        "deepseek_v4_1_flash": ds_sum,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(
        json.dumps(
            {
                "gate1_decision": decision,
                "qwen4_max_means": qw_sum.get("means"),
                "qwen4_max_buckets": qw_sum.get("three_bucket_event_shares"),
                "deepseek_means": ds_sum.get("means"),
                "deepseek_buckets": ds_sum.get("three_bucket_event_shares"),
            },
            indent=2,
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
