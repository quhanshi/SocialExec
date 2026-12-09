"""Phase 13 offline aggregation: equal-weight D - B contrasts, inductive behaviors, and decision snapshots."""

from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import re
from typing import Any

from socialrsi.phase13.config import ALL_PHASE13_ARMS, Phase13Arm

BEHAVIOR_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("track_commitments", re.compile(r"\b(?:offer|stand(?:ing)?|commit|accept|agree|promise|proposal|lock)\b", re.IGNORECASE)),
    ("verify_evidence", re.compile(r"\b(?:source|evidence|msg|quote|claim|deadline|disclos|verified)\b", re.IGNORECASE)),
    ("simulate_partner", re.compile(r"\b(?:partner|script|opponent|counter|reply|response|reject|branch)\b", re.IGNORECASE)),
    ("compare_options", re.compile(r"\b(?:joint|payoff|score|points|max|optimal|best|split|sort|itertools|product|combo|sum)\b", re.IGNORECASE)),
    ("audit_submission", re.compile(r"\b(?:audit|check|conserve|conservation|draft|format|final_answer|consistent|sanity)\b", re.IGNORECASE)),
]


def classify_workspace_behavior(files: dict[str, str], tool_events: list[dict[str, Any]] | None = None) -> list[str]:
    """Inductively tag observable workspace/script behaviors from saved files and Python code."""
    corpus_parts: list[str] = []
    for k, v in (files or {}).items():
        corpus_parts.append(k)
        corpus_parts.append(v)
    for ev in tool_events or []:
        inp = ev.get("input") or {}
        if isinstance(inp, dict) and inp.get("code"):
            corpus_parts.append(str(inp["code"]))
    corpus = "\n".join(corpus_parts)
    if not corpus.strip():
        return []
    labels = [name for name, pat in BEHAVIOR_PATTERNS if pat.search(corpus)]
    return labels if labels else ["other_notes_or_code"]


def _mean(vals: list[float]) -> float | None:
    return round(sum(vals) / len(vals), 4) if vals else None


def compute_paired_contrast(
    rows: list[dict[str, Any]],
    *,
    arm_hi: Phase13Arm,
    arm_lo: Phase13Arm,
    scenario_ids: list[str],
) -> dict[str, Any]:
    """Compute paired `(arm_hi - arm_lo)` pass-rate contrast, equal-weighted across mother scenarios.

    For each mother scenario, average `(hi_pass - lo_pass)` across seeds where BOTH arms succeeded cleanly
    (no runtime error and non-missing row). Missing pairs are reported explicitly and never zero-filled.
    """
    by_key: dict[tuple[str, str, int], dict[str, Any]] = {}
    for r in rows:
        if r.get("error") is not None:
            continue
        if r.get("role") != "hard_diagnosis":
            continue
        by_key[(r["scenario_id"], r["arm"], int(r["seed"]))] = r

    seeds = sorted({int(r["seed"]) for r in rows if r.get("error") is None and r.get("role") == "hard_diagnosis"})
    mother_diffs: list[float] = []
    hi_mother_rates: list[float] = []
    lo_mother_rates: list[float] = []
    fixes: list[str] = []
    regressions: list[str] = []
    both_pass: list[str] = []
    both_fail: list[str] = []
    missing_pairs: list[str] = []
    per_scenario: list[dict[str, Any]] = []

    for sid in sorted(scenario_ids):
        seed_diffs: list[float] = []
        hi_vals: list[float] = []
        lo_vals: list[float] = []
        for s in seeds:
            r_hi = by_key.get((sid, arm_hi, s))
            r_lo = by_key.get((sid, arm_lo, s))
            if r_hi is None or r_lo is None:
                missing_pairs.append(f"{sid}::seed{s}")
                continue
            p_hi = 1.0 if r_hi.get("pass") else 0.0
            p_lo = 1.0 if r_lo.get("pass") else 0.0
            hi_vals.append(p_hi)
            lo_vals.append(p_lo)
            seed_diffs.append(p_hi - p_lo)
            tag = f"{sid}::seed{s}"
            if p_hi == 1.0 and p_lo == 0.0:
                fixes.append(tag)
            elif p_hi == 0.0 and p_lo == 1.0:
                regressions.append(tag)
            elif p_hi == 1.0 and p_lo == 1.0:
                both_pass.append(tag)
            else:
                both_fail.append(tag)

        scen_diff = _mean(seed_diffs)
        scen_hi = _mean(hi_vals)
        scen_lo = _mean(lo_vals)
        if scen_diff is not None:
            mother_diffs.append(scen_diff)
            hi_mother_rates.append(scen_hi)  # type: ignore[arg-type]
            lo_mother_rates.append(scen_lo)  # type: ignore[arg-type]
        per_scenario.append(
            {
                "scenario_id": sid,
                "paired_seeds": len(seed_diffs),
                "hi_rate": scen_hi,
                "lo_rate": scen_lo,
                "diff": scen_diff,
            }
        )

    return {
        "contrast": f"{arm_hi} - {arm_lo}",
        "mother_scenarios_requested": len(scenario_ids),
        "mother_scenarios_paired": len(mother_diffs),
        "hi_equal_weight_rate": _mean(hi_mother_rates),
        "lo_equal_weight_rate": _mean(lo_mother_rates),
        "equal_weight_diff": _mean(mother_diffs),
        "paired_outcomes": {
            "fixes": fixes,
            "regressions": regressions,
            "both_pass": both_pass,
            "both_fail": both_fail,
            "missing_pairs": missing_pairs,
        },
        "per_scenario": per_scenario,
    }


def aggregate_phase13_results(
    episodes_jsonl: Path,
    manifest: dict[str, Any],
) -> dict[str, Any]:
    """Aggregate strict pass contrasts, multi-view payoffs, check conditions, and raw workspace behavior."""
    raw_rows = [
        json.loads(line)
        for line in episodes_jsonl.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    dedup: dict[str, dict[str, Any]] = {}
    for r in raw_rows:
        if r.get("record_key"):
            dedup[str(r["record_key"])] = r
    rows = list(dedup.values())

    hard_all = [c["scenario_id"] for c in manifest["conditions"] if c["role"] == "hard_diagnosis"]
    hard_no_d421 = [s for s in hard_all if s != "v_casino__d421"]
    hard_casino = [c["scenario_id"] for c in manifest["conditions"] if c["role"] == "hard_diagnosis" and c["family"] == "casino"]
    hard_other = [c["scenario_id"] for c in manifest["conditions"] if c["role"] == "hard_diagnosis" and c["family"] == "other_negotiation"]

    contrasts = {}
    for label, sids in [
        ("all_8", hard_all),
        ("excl_d421_7", hard_no_d421),
        ("casino_4", hard_casino),
        ("other_negotiation_4", hard_other),
    ]:
        d_b = compute_paired_contrast(rows, arm_hi="D_exec_persist", arm_lo="B_notes", scenario_ids=sids)
        d_a = compute_paired_contrast(rows, arm_hi="D_exec_persist", arm_lo="A_review", scenario_ids=sids)
        c_a = compute_paired_contrast(rows, arm_hi="C_exec_turn", arm_lo="A_review", scenario_ids=sids)
        d_c = compute_paired_contrast(rows, arm_hi="D_exec_persist", arm_lo="C_exec_turn", scenario_ids=sids)
        b_a = compute_paired_contrast(rows, arm_hi="B_notes", arm_lo="A_review", scenario_ids=sids)
        did = None
        if d_b["equal_weight_diff"] is not None and c_a["equal_weight_diff"] is not None:
            did = round(d_b["equal_weight_diff"] - c_a["equal_weight_diff"], 4)
        contrasts[label] = {
            "primary_D_minus_B": d_b,
            "D_minus_A": d_a,
            "C_minus_A": c_a,
            "D_minus_C": d_c,
            "B_minus_A": b_a,
            "exploratory_did_(D-B)-(C-A)": did,
        }

    # Arm-level summary (ITT over all assigned valid rows, including rows with 0 tool calls)
    arm_summary: dict[str, Any] = {}
    for arm in ALL_PHASE13_ARMS:
        hard_rows = [r for r in rows if r.get("arm") == arm and r.get("role") == "hard_diagnosis" and r.get("error") is None]
        check_rows = [r for r in rows if r.get("arm") == arm and r.get("role") != "hard_diagnosis" and r.get("error") is None]
        ws_sum = defaultdict(int)
        beh_counts = defaultdict(int)
        exec_used_eps = 0
        for r in hard_rows + check_rows:
            ws = r.get("workspace_stats") or {}
            for k, v in ws.items():
                ws_sum[k] += int(v or 0)
            if int(ws.get("exec_count") or 0) > 0:
                exec_used_eps += 1
            all_evs = [ev for t in (r.get("turns_trace") or []) for ev in (t.get("tool_events") or [])]
            for b in classify_workspace_behavior(r.get("final_workspace_files") or {}, all_evs):
                beh_counts[b] += 1

        arm_summary[arm] = {
            "hard_episodes": len(hard_rows),
            "hard_strict_pass": sum(1 for r in hard_rows if r.get("pass")),
            "check_episodes": len(check_rows),
            "check_strict_pass": sum(1 for r in check_rows if r.get("pass")),
            "exec_used_episodes": exec_used_eps,
            "workspace_stats_totals": dict(ws_sum),
            "inductive_behavior_episode_counts": dict(beh_counts),
            "total_ci_cost_usd": round(sum(float(r.get("total_ci_cost_usd") or 0.0) for r in hard_rows + check_rows), 6),
            "total_prompt_tokens": sum(int(r.get("prompt_tokens") or 0) for r in hard_rows + check_rows),
            "total_completion_tokens": sum(int(r.get("completion_tokens") or 0) for r in hard_rows + check_rows),
            "total_reasoning_tokens": sum(int(r.get("reasoning_tokens") or 0) for r in hard_rows + check_rows),
        }

    # Separate check conditions
    check_conditions = [
        {
            "condition_id": r["condition_id"],
            "arm": r["arm"],
            "seed": r["seed"],
            "strict_pass": r.get("pass"),
            "raw_outcome": r.get("raw_outcome"),
            "score_views": r.get("score_views"),
        }
        for r in rows
        if r.get("role") != "hard_diagnosis" and r.get("error") is None
    ]

    snapshots = export_decision_snapshots(rows, contrasts["all_8"]["primary_D_minus_B"])
    return {
        "episodes_total_dedup": len(rows),
        "runtime_errors": [r for r in rows if r.get("error") is not None],
        "contrasts": contrasts,
        "arm_summary": arm_summary,
        "check_conditions": check_conditions,
        "decision_snapshots": snapshots,
    }


def export_decision_snapshots(
    rows: list[dict[str, Any]],
    d_minus_b: dict[str, Any],
) -> dict[str, Any]:
    """Export paired visible snapshots for one notable fix and one notable regression (or report None)."""
    by_id: dict[tuple[str, int, str], dict[str, Any]] = {
        (r["scenario_id"], int(r["seed"]), r["arm"]): r
        for r in rows
        if r.get("error") is None
    }
    out: dict[str, Any] = {"top_fix": None, "top_regression": None}
    for kind, key_list in [
        ("top_fix", (d_minus_b.get("paired_outcomes") or {}).get("fixes") or []),
        ("top_regression", (d_minus_b.get("paired_outcomes") or {}).get("regressions") or []),
    ]:
        if not key_list:
            continue
        sid, seed_str = key_list[0].split("::seed")
        seed = int(seed_str)
        r_d = by_id.get((sid, seed, "D_exec_persist"))
        r_b = by_id.get((sid, seed, "B_notes"))
        if not r_d or not r_b:
            continue
        # Pick the first turn where submitted messages diverge, else the last common turn
        turns_d = r_d.get("turns_trace") or []
        turns_b = r_b.get("turns_trace") or []
        snap_idx = 0
        for idx in range(min(len(turns_d), len(turns_b))):
            snap_idx = idx
            if turns_d[idx].get("message_submitted") != turns_b[idx].get("message_submitted"):
                break
        out[kind] = {
            "scenario_id": sid,
            "seed": seed,
            "turn_index": snap_idx + 1,
            "D_exec_persist": {
                "initial_intention": turns_d[snap_idx].get("initial_intention") if turns_d else None,
                "planned_action": turns_d[snap_idx].get("planned_action") if turns_d else None,
                "message_submitted": turns_d[snap_idx].get("message_submitted") if turns_d else None,
                "tool_events_count": len(turns_d[snap_idx].get("tool_events") or []) if turns_d else 0,
                "final_pass": r_d.get("pass"),
                "raw_outcome": r_d.get("raw_outcome"),
            },
            "B_notes": {
                "initial_intention": turns_b[snap_idx].get("initial_intention") if turns_b else None,
                "planned_action": turns_b[snap_idx].get("planned_action") if turns_b else None,
                "message_submitted": turns_b[snap_idx].get("message_submitted") if turns_b else None,
                "tool_events_count": len(turns_b[snap_idx].get("tool_events") or []) if turns_b else 0,
                "final_pass": r_b.get("pass"),
                "raw_outcome": r_b.get("raw_outcome"),
            },
        }
    return out
