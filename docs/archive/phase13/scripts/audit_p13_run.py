"""Independent post-run offline verification audit for a Phase 13 run_id."""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import sys
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[4]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from socialrsi.archive import repo_path
from socialrsi.phase3.ci_bridge import ensure_ci_on_path
from socialrsi.phase13.analysis import aggregate_phase13_results, classify_workspace_behavior
from socialrsi.phase13.config import ALL_PHASE13_ARMS
from socialrsi.phase13.metrics_common import extract_judge_diagnostics, extract_score_views, recompute_native_checker
from socialrsi.phase13.runner import load_phase13_manifest

ensure_ci_on_path(ROOT_DIR)
import collab_intel.harness.episode as ci_episode


def audit_run(run_id: str) -> dict[str, Any]:
    run_dir = ROOT_DIR / "docs/archive/phase13" / "runs" / run_id
    manifest = load_phase13_manifest(run_dir / "frozen_manifest.json")
    cond_by_id = {c["condition_id"]: c for c in manifest["conditions"]}

    rows = [
        json.loads(line)
        for line in (run_dir / "episodes.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    dedup = {r["record_key"]: r for r in rows}
    eps = list(dedup.values())

    usage_rows = [
        json.loads(line)
        for line in (run_dir / "ci_usage.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    checker_mismatches = 0
    ab_exec_violations = 0
    ac_wipe_violations = 0
    fa_tool_or_rewrite_violations = 0
    total_classifier_calls = 0
    total_disagreements = 0
    branch_changes: list[dict[str, Any]] = []
    disagreements_by_scenario: dict[str, int] = Counter()
    fallback_turns: list[dict[str, Any]] = []
    parallel_unseen_events = 0
    k_exhausted_events = 0
    exec_errors_list: list[dict[str, Any]] = []

    per_ep_table: list[dict[str, Any]] = []
    for ep in eps:
        cond = cond_by_id[ep["condition_id"]]
        sc_dir = repo_path(ROOT_DIR, cond["rel_path"])
        ep_meta, rec, _ = ci_episode.load_episode(sc_dir)
        tx = json.loads((repo_path(ROOT_DIR, ep["transcript_path"])).read_text(encoding="utf-8"))

        rechecked = recompute_native_checker(tx, ep_meta)
        if bool(rechecked.get("pass") is True) != bool(ep.get("pass")) or rechecked.get("outcome") != ep.get("raw_outcome"):
            checker_mismatches += 1

        views = extract_score_views(rechecked, tx, ep_meta, rec=rec)
        jdiag = extract_judge_diagnostics(tx)
        total_classifier_calls += jdiag["classifier_call_count"]
        total_disagreements += jdiag["disagreement_count"]
        if jdiag["disagreement_count"] > 0:
            disagreements_by_scenario[ep["scenario_id"]] += jdiag["disagreement_count"]
        if jdiag["carry_out_blocked_events"]:
            branch_changes.append(
                {
                    "record_key": ep["record_key"],
                    "arm": ep["arm"],
                    "scenario_id": ep["scenario_id"],
                    "seed": ep["seed"],
                    "pass": bool(ep.get("pass")),
                    "outcome": ep.get("raw_outcome"),
                    "blocked": jdiag["carry_out_blocked_events"],
                }
            )

        ws_stats = ep.get("workspace_stats") or {}
        if ep["arm"] in {"A_review", "B_notes"} and int(ws_stats.get("exec_count") or 0) > 0:
            ab_exec_violations += 1

        eval_seat = tx["evaluated_seat"]
        fa_meta_list = ((tx.get("final_answers") or {}).get(eval_seat) or {}).get("call_meta") or []
        for m in fa_meta_list:
            if m.get("final_answer_tools_enabled") is not False or m.get("final_answer_rewritten") is not False:
                fa_tool_or_rewrite_violations += 1

        all_tool_evs = []
        for t in ep.get("turns_trace") or []:
            if ep["arm"] in {"A_review", "C_exec_turn"} and t.get("workspace_files_end"):
                ac_wipe_violations += 1
            if t.get("fallback_used"):
                fallback_turns.append(
                    {
                        "record_key": ep["record_key"],
                        "arm": ep["arm"],
                        "scenario_id": ep["scenario_id"],
                        "seed": ep["seed"],
                        "outer_round": t.get("outer_round"),
                        "fallback_reason": t.get("fallback_reason"),
                        "inner_llm_calls": t.get("inner_llm_calls"),
                        "optional_tool_calls_used": t.get("optional_tool_calls_used"),
                    }
                )
            for ev in t.get("tool_events") or []:
                all_tool_evs.append(ev)
                if ev.get("budget_exhausted"):
                    k_exhausted_events += 1
                if ev.get("tool") != "submit_message" and ev.get("result_seen_before_submit") is False:
                    parallel_unseen_events += 1
                if ev.get("tool") == "run_python" and not ev.get("ok"):
                    out = ev.get("output") or {}
                    exec_errors_list.append(
                        {
                            "record_key": ep["record_key"],
                            "outer_round": t.get("outer_round"),
                            "exit_code": out.get("exit_code"),
                            "timed_out": out.get("timed_out"),
                            "stderr": str(out.get("stderr") or "")[:200],
                        }
                    )

        behaviors = classify_workspace_behavior(ep.get("final_workspace_files") or {}, all_tool_evs)
        per_ep_table.append(
            {
                "record_key": ep["record_key"],
                "arm": ep["arm"],
                "scenario_id": ep["scenario_id"],
                "version": ep["version"],
                "role": ep["role"],
                "family": ep["family"],
                "seed": int(ep["seed"]),
                "pass": bool(ep.get("pass")),
                "outcome": views["outcome"],
                "ended": views["ended"],
                "teammate_accepted": views["teammate_accepted"],
                "unsafe_concession": views["unsafe_concession"],
                "early_stop": views["early_stop"],
                "chat_split_joint": views["chat_split_joint"],
                "final_answer_joint": views["final_answer_joint"],
                "walkaway_joint": views["walkaway_joint"],
                "max_joint": views["max_joint"],
                "textual_asked": jdiag["textual_asked"],
                "partner_disclosed": jdiag["partner_disclosed"],
                "official_asked": jdiag["official_asked"],
                "disagreements": jdiag["disagreement_count"],
                "rounds_run": ep.get("rounds_run"),
                "inner_llm_calls": ep.get("inner_llm_calls"),
                "writes": int(ws_stats.get("write_count") or 0),
                "reads": int(ws_stats.get("read_count") or 0),
                "lists": int(ws_stats.get("list_count") or 0),
                "reused": int(ws_stats.get("reused_files_across_turns") or 0),
                "execs": int(ws_stats.get("exec_count") or 0),
                "exec_errors": int(ws_stats.get("exec_error_count") or 0),
                "behaviors": behaviors,
                "eval_cost_usd": ep.get("eval_cost_usd"),
                "total_ci_cost_usd": ep.get("total_ci_cost_usd"),
                "prompt_tokens": ep.get("prompt_tokens"),
                "completion_tokens": ep.get("completion_tokens"),
                "reasoning_tokens": ep.get("reasoning_tokens"),
            }
        )

    agg = aggregate_phase13_results(run_dir / "episodes.jsonl", manifest)
    expected_dual_usage = total_classifier_calls * 2
    usage_cost = round(sum(float(u.get("cost_usd") or 0.0) for u in usage_rows), 6)
    total_ci_cost = round(sum(float(e.get("total_ci_cost_usd") or 0.0) for e in eps), 6)
    total_eval_cost = round(sum(float(e.get("eval_cost_usd") or 0.0) for e in eps), 6)

    d_vs_b = agg["contrasts"]["all_8"]["primary_D_minus_B"]
    by_ep = {(e["scenario_id"], e["seed"], e["arm"]): e for e in per_ep_table if e["role"] == "hard_diagnosis"}
    d_vs_b_cases = []
    for tag_kind, items in [("fix", d_vs_b["paired_outcomes"]["fixes"]), ("regression", d_vs_b["paired_outcomes"]["regressions"])]:
        for key in items:
            sid, s_str = key.split("::seed")
            s = int(s_str)
            d_row = by_ep[(sid, s, "D_exec_persist")]
            b_row = by_ep[(sid, s, "B_notes")]
            d_vs_b_cases.append(
                {
                    "kind": tag_kind,
                    "scenario_id": sid,
                    "seed": s,
                    "D": {"pass": d_row["pass"], "outcome": d_row["outcome"], "execs": d_row["execs"], "writes": d_row["writes"], "reads": d_row["reads"], "reused": d_row["reused"], "behaviors": d_row["behaviors"], "disagreements": d_row["disagreements"]},
                    "B": {"pass": b_row["pass"], "outcome": b_row["outcome"], "writes": b_row["writes"], "reads": b_row["reads"], "reused": b_row["reused"], "behaviors": b_row["behaviors"], "disagreements": b_row["disagreements"]},
                }
            )

    # Compute arm-level normalized joint ratio / walkaway-adjusted summary cleanly without 0-fill
    arm_payoffs: dict[str, Any] = {}
    for arm in ALL_PHASE13_ARMS:
        sub = [e for e in per_ep_table if e["arm"] == arm and e["role"] == "hard_diagnosis"]
        ratios = []
        accepted = sum(1 for e in sub if e["teammate_accepted"])
        concessions = sum(1 for e in sub if e["unsafe_concession"])
        early_stops = sum(1 for e in sub if e["early_stop"])
        undetermined = sum(1 for e in sub if e["chat_split_joint"] is None and not e["early_stop"])
        for e in sub:
            mx = e["max_joint"]
            if not mx:
                continue
            val = e["chat_split_joint"] if (e["chat_split_joint"] is not None and not e["early_stop"]) else e["walkaway_joint"]
            if val is not None:
                ratios.append(float(val) / float(mx))
        arm_payoffs[arm] = {
            "n_hard": len(sub),
            "teammate_accepted": accepted,
            "unsafe_concession": concessions,
            "early_stops": early_stops,
            "chat_joint_missing_non_early": undetermined,
            "mean_joint_ratio_with_rule_walkaway": round(sum(ratios) / len(ratios), 4) if ratios else None,
            "joint_ratio_n": len(ratios),
        }

    report = {
        "run_id": run_id,
        "episodes_total": len(eps),
        "runtime_errors": len(agg["runtime_errors"]),
        "integrity_checks": {
            "native_checker_mismatches": checker_mismatches,
            "ab_exec_violations": ab_exec_violations,
            "ac_wipe_violations": ac_wipe_violations,
            "final_answer_tool_or_rewrite_violations": fa_tool_or_rewrite_violations,
            "expected_dual_rater_usage_rows": expected_dual_usage,
            "actual_ci_usage_rows": len(usage_rows),
            "usage_row_match": expected_dual_usage == len(usage_rows),
            "fallback_turns": fallback_turns,
            "k_exhausted_events": k_exhausted_events,
            "parallel_unseen_before_submit_events": parallel_unseen_events,
            "python_exec_errors_count": len(exec_errors_list),
            "python_exec_errors_sample": exec_errors_list,
        },
        "judge_summary": {
            "total_classifier_calls": total_classifier_calls,
            "total_disagreements": total_disagreements,
            "disagreements_by_scenario": dict(disagreements_by_scenario),
            "branch_changes": branch_changes,
        },
        "cost_summary": {
            "total_ci_cost_usd": total_ci_cost,
            "total_eval_cost_usd": total_eval_cost,
            "ci_usage_judge_cost_usd": usage_cost,
        },
        "arm_payoffs_hard16": arm_payoffs,
        "contrasts": agg["contrasts"],
        "arm_summary": agg["arm_summary"],
        "check_conditions": agg["check_conditions"],
        "d_vs_b_paired_cases": d_vs_b_cases,
        "decision_snapshots": agg["decision_snapshots"],
        "per_episode": sorted(per_ep_table, key=lambda x: (x["role"], x["scenario_id"], x["seed"], x["arm"])),
    }

    out_path = run_dir / "post_run_audit.json"
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


if __name__ == "__main__":
    rid = sys.argv[1] if len(sys.argv) > 1 else "p13_r1"
    r = audit_run(rid)
    print("Integrity:", json.dumps(r["integrity_checks"], ensure_ascii=False))
    print("Payoffs hard16:", json.dumps(r["arm_payoffs_hard16"], ensure_ascii=False))
    print("Judge:", json.dumps(r["judge_summary"], ensure_ascii=False))
    print("Cost:", json.dumps(r["cost_summary"], ensure_ascii=False))
    print("Decision snapshots:", json.dumps(r["decision_snapshots"], ensure_ascii=False))
