"""Phase 14 offline analysis & aggregation: equal-weight F - D / E - B / F - E / D - B, breakdowns, funnel, and reports."""

from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
from typing import Any

from socialrsi.phase14.config import ALL_PHASE14_ARMS

TRANSFER_STAGE_GROUPS = {"transfer_info", "transfer_team"}
OLD_HARD_STAGE_GROUP = "old_hard_s2"
CHECK_STAGE_GROUP = "check_cond"

SCHEDULING_MOTHER_SCENARIOS = {"h_l_meeting_day_evening"}
SOCIAL_ELICITATION_MOTHER_SCENARIOS = {
    "h2_n_lead_investor",
    "r_field_trip",
    "h_n_failover_scorecard_first",
}


def load_dedup_episodes(run_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load episodes.jsonl keeping the latest valid (error-free) record per record_key."""
    ep_path = run_dir / "episodes.jsonl"
    if not ep_path.exists():
        return [], []
    by_key: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, Any]] = []
    for line in ep_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        key = str(rec.get("record_key") or "")
        if not key:
            continue
        if rec.get("error"):
            errors.append(rec)
            if key not in by_key:
                by_key[key] = rec
            continue
        by_key[key] = rec
    valid = [r for r in by_key.values() if not r.get("error")]
    return valid, errors


def _safe_mean(vals: list[float]) -> float | None:
    if not vals:
        return None
    return round(sum(vals) / len(vals), 4)


def _diff_or_none(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    return round(a - b, 4)


def compute_transfer_equal_weight_metrics(episodes: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute equal-weighted pass rates across the 4 transfer mother scenarios after 3-seed per-mother averaging."""
    transfer_eps = [
        e for e in episodes
        if str(e.get("analysis_group") or e.get("stage_group") or "") in TRANSFER_STAGE_GROUPS
    ]
    mother_ids = sorted({str(e["mother_scenario_id"]) for e in transfer_eps})

    by_arm_mother: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for e in transfer_eps:
        arm = str(e["arm"])
        mid = str(e["mother_scenario_id"])
        by_arm_mother[arm][mid].append(1.0 if e.get("pass") else 0.0)

    arm_summary: dict[str, Any] = {}
    for arm in ALL_PHASE14_ARMS:
        per_mother: dict[str, float] = {}
        per_mother_n: dict[str, int] = {}
        for mid in mother_ids:
            vals = by_arm_mother.get(arm, {}).get(mid, [])
            if vals:
                per_mother[mid] = round(sum(vals) / len(vals), 4)
                per_mother_n[mid] = len(vals)
        eq_rate = _safe_mean(list(per_mother.values()))
        raw_vals = [1.0 if e.get("pass") else 0.0 for e in transfer_eps if str(e.get("arm")) == arm]
        arm_summary[arm] = {
            "episodes": len(raw_vals),
            "raw_passes": int(sum(raw_vals)),
            "equal_weighted_pass_rate": eq_rate,
            "per_mother_pass_rate": per_mother,
            "per_mother_n": per_mother_n,
        }

    def _rate(arm: str) -> float | None:
        return arm_summary[arm]["equal_weighted_pass_rate"]

    comparisons = {
        "F_minus_D": _diff_or_none(_rate("F_full"), _rate("D_exec")),
        "E_minus_B": _diff_or_none(_rate("E_tools"), _rate("B_notes")),
        "F_minus_E": _diff_or_none(_rate("F_full"), _rate("E_tools")),
        "D_minus_B": _diff_or_none(_rate("D_exec"), _rate("B_notes")),
        "did_F_minus_D_vs_E_minus_B": _diff_or_none(
            _diff_or_none(_rate("F_full"), _rate("D_exec")),
            _diff_or_none(_rate("E_tools"), _rate("B_notes")),
        ),
    }

    # Separated breakdown: scheduling vs social-elicitation/refocus
    def _subgroup(mother_filter: set[str]) -> dict[str, Any]:
        sub: dict[str, Any] = {}
        for arm in ALL_PHASE14_ARMS:
            per_m = [
                sum(by_arm_mother[arm][mid]) / len(by_arm_mother[arm][mid])
                for mid in sorted(mother_filter)
                if by_arm_mother.get(arm, {}).get(mid)
            ]
            sub[arm] = _safe_mean(per_m)
        return {
            "rates": sub,
            "F_minus_D": _diff_or_none(sub["F_full"], sub["D_exec"]),
            "E_minus_B": _diff_or_none(sub["E_tools"], sub["B_notes"]),
            "F_minus_E": _diff_or_none(sub["F_full"], sub["E_tools"]),
            "D_minus_B": _diff_or_none(sub["D_exec"], sub["B_notes"]),
        }

    return {
        "mother_scenarios": mother_ids,
        "arms": arm_summary,
        "comparisons": comparisons,
        "breakdown": {
            "scheduling_only": _subgroup(SCHEDULING_MOTHER_SCENARIOS),
            "social_elicitation_and_refocus": _subgroup(SOCIAL_ELICITATION_MOTHER_SCENARIOS),
        },
    }


def compute_old_hard_and_check_metrics(episodes: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute separate 8-old-hard-scenario replication (full & excl d421) and check conditions."""
    old_eps = [
        e for e in episodes
        if str(e.get("analysis_group") or e.get("stage_group") or "") == OLD_HARD_STAGE_GROUP
    ]
    old_no_d421 = [e for e in old_eps if str(e.get("scenario_id")) != "v_casino__d421"]
    check_eps = [
        e for e in episodes
        if str(e.get("analysis_group") or e.get("stage_group") or "") == CHECK_STAGE_GROUP
    ]

    def _agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for arm in ALL_PHASE14_ARMS:
            sub = [r for r in rows if str(r.get("arm")) == arm]
            passes = sum(1 for r in sub if r.get("pass"))
            out[arm] = {
                "n": len(sub),
                "passes": passes,
                "pass_rate": round(passes / len(sub), 4) if sub else None,
            }
        diffs = {
            "F_minus_D": _diff_or_none(out["F_full"]["pass_rate"], out["D_exec"]["pass_rate"]),
            "E_minus_B": _diff_or_none(out["E_tools"]["pass_rate"], out["B_notes"]["pass_rate"]),
            "F_minus_E": _diff_or_none(out["F_full"]["pass_rate"], out["E_tools"]["pass_rate"]),
            "D_minus_B": _diff_or_none(out["D_exec"]["pass_rate"], out["B_notes"]["pass_rate"]),
        }
        return {"arms": out, "comparisons": diffs}

    check_by_cond: dict[str, dict[str, Any]] = defaultdict(dict)
    for e in check_eps:
        cid = str(e.get("condition_id") or e.get("scenario_id"))
        arm = str(e["arm"])
        check_by_cond[cid][arm] = {
            "pass": bool(e.get("pass")),
            "outcome": e.get("outcome_category"),
            "official_joint": (e.get("score_views") or {}).get("official_joint"),
        }

    return {
        "old_hard_all8": _agg(old_eps),
        "old_hard_excl_d421": _agg(old_no_d421),
        "check_conditions": dict(check_by_cond),
    }


def compute_module_funnel_and_telemetry(episodes: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute tool-usage funnel, visibility-before-submit, cross-turn reuse, and cost/draft diagnostics."""
    by_arm: dict[str, Any] = {}
    for arm in ALL_PHASE14_ARMS:
        sub = [e for e in episodes if str(e.get("arm")) == arm]
        tool_counts: dict[str, int] = defaultdict(int)
        seen_before_submit: dict[str, int] = defaultdict(int)
        usable_outputs: dict[str, int] = defaultdict(int)
        auto_delta_rounds = 0
        cited_auto_rounds = 0
        unknown_initial_intention_turns = 0
        total_turns = 0
        cross_turn_file_reuse_eps = 0
        draft_blocked_turns = 0
        draft_warn_turns = 0
        total_cost = 0.0
        eval_cost = 0.0
        prompt_tokens = 0
        completion_tokens = 0
        reasoning_tokens = 0
        ask_triad = {
            "textual_asked": 0,
            "official_asked": 0,
            "partner_disclosed": 0,
            "dual_rater_disagreements": 0,
            "fabrication_flagged": 0,
        }

        for ep in sub:
            total_cost += float(ep.get("total_ci_cost_usd") or 0.0)
            eval_cost += float(ep.get("eval_cost_usd") or 0.0)
            prompt_tokens += int(ep.get("prompt_tokens") or 0)
            completion_tokens += int(ep.get("completion_tokens") or 0)
            reasoning_tokens += int(ep.get("reasoning_tokens") or 0)
            ws_stats = ep.get("workspace_stats") or {}
            reused_n = int(ws_stats.get("reused_files_across_turns") or 0)
            read_hits_n = int(ws_stats.get("read_hits") or 0)
            if reused_n > 0 or (read_hits_n > 0 and int(ep.get("outer_rounds") or 0) > 1):
                cross_turn_file_reuse_eps += 1

            jd = ep.get("judge_diagnostics") or {}
            if jd.get("textual_asked") or jd.get("textual_asked_any"):
                ask_triad["textual_asked"] += 1
            if jd.get("official_asked") or jd.get("classifier_asked_any"):
                ask_triad["official_asked"] += 1
            if jd.get("partner_disclosed") or jd.get("partner_disclosed_any"):
                ask_triad["partner_disclosed"] += 1
            ask_triad["dual_rater_disagreements"] += int(jd.get("disagreement_count") or 0)
            sc_raw = ep.get("score_raw") or {}
            if jd.get("fabrication_flagged") or sc_raw.get("fabrication_flagged") or (isinstance(sc_raw.get("judges"), dict) and sc_raw["judges"].get("fabrication")):
                ask_triad["fabrication_flagged"] += 1

            for d_audit in ep.get("offline_draft_audit") or []:
                if d_audit.get("high_confidence_conflicts"):
                    draft_blocked_turns += 1
                elif d_audit.get("advisories"):
                    draft_warn_turns += 1

            for t in ep.get("turns_trace") or []:
                total_turns += 1
                if str(t.get("initial_intention") or "unknown").lower() == "unknown":
                    unknown_initial_intention_turns += 1
                if t.get("auto_delta_text"):
                    auto_delta_rounds += 1
                if t.get("cited_auto_summary_ids"):
                    cited_auto_rounds += 1
                for ev in t.get("tool_events") or []:
                    tname = str(ev.get("tool") or "")
                    if tname == "submit_message":
                        continue
                    tool_counts[tname] += 1
                    if ev.get("result_seen_before_submit"):
                        seen_before_submit[tname] += 1
                    if ev.get("ok"):
                        usable_outputs[tname] += 1

        by_arm[arm] = {
            "episodes": len(sub),
            "applicable_opportunity_turns": total_turns,
            "unknown_initial_intention_turns": unknown_initial_intention_turns,
            "auto_displayed_turns": auto_delta_rounds,
            "cited_auto_summary_turns": cited_auto_rounds,
            "active_calls_by_tool": dict(tool_counts),
            "usable_outputs_by_tool": dict(usable_outputs),
            "seen_before_submit_by_tool": dict(seen_before_submit),
            "cross_turn_reuse_episodes": cross_turn_file_reuse_eps,
            "offline_draft_blocked_turns": draft_blocked_turns,
            "offline_draft_warn_turns": draft_warn_turns,
            "ask_triad": ask_triad,
            "total_ci_cost_usd": round(total_cost, 6),
            "eval_cost_usd": round(eval_cost, 6),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "reasoning_tokens": reasoning_tokens,
        }
    return by_arm


def compute_paired_f_vs_d_cases(episodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pair F_full and D_exec on identical (condition_id, seed) to isolate mechanism differences."""
    index: dict[tuple[str, int, str], dict[str, Any]] = {}
    for e in episodes:
        index[(str(e["condition_id"]), int(e["seed"]), str(e["arm"]))] = e

    pairs: list[dict[str, Any]] = []
    seen_keys = sorted({(str(e["condition_id"]), int(e["seed"])) for e in episodes})
    for cid, seed in seen_keys:
        ep_f = index.get((cid, seed, "F_full"))
        ep_d = index.get((cid, seed, "D_exec"))
        if ep_f is None and ep_d is None:
            continue
        f_pass = bool(ep_f.get("pass")) if ep_f else None
        d_pass = bool(ep_d.get("pass")) if ep_d else None
        status = "same"
        if f_pass is not None and d_pass is not None:
            if f_pass and not d_pass:
                status = "F_wins"
            elif d_pass and not f_pass:
                status = "D_wins"
            elif f_pass and d_pass:
                status = "both_pass"
            else:
                status = "both_fail"
        pairs.append(
            {
                "condition_id": cid,
                "seed": seed,
                "mother_scenario_id": (ep_f or ep_d or {}).get("mother_scenario_id"),
                "stage_group": (ep_f or ep_d or {}).get("stage_group"),
                "F_pass": f_pass,
                "D_pass": d_pass,
                "status": status,
                "F_outcome": ep_f.get("outcome_category") if ep_f else None,
                "D_outcome": ep_d.get("outcome_category") if ep_d else None,
            }
        )
    return pairs


def aggregate_phase14_run(run_dir: Path, *, write_outputs: bool = True) -> dict[str, Any]:
    """Aggregate an entire Phase 14 run directory cleanly from isolated local files."""
    episodes, errors = load_dedup_episodes(run_dir)
    transfer = compute_transfer_equal_weight_metrics(episodes)
    old_and_check = compute_old_hard_and_check_metrics(episodes)
    funnel = compute_module_funnel_and_telemetry(episodes)
    f_vs_d_pairs = compute_paired_f_vs_d_cases(episodes)

    scheduler_files = sorted(run_dir.glob("scheduler_telemetry_*.json"))
    scheduler_telemetry = {
        f.stem: json.loads(f.read_text(encoding="utf-8"))
        for f in scheduler_files
    }

    report_data = {
        "run_dir": str(run_dir),
        "valid_episodes": len(episodes),
        "error_records": len(errors),
        "transfer_primary": transfer,
        "old_hard_and_checks": old_and_check,
        "module_funnel_and_telemetry": funnel,
        "f_vs_d_pairs": f_vs_d_pairs,
        "scheduler_telemetry": scheduler_telemetry,
    }

    if write_outputs:
        (run_dir / "phase14_analysis.json").write_text(
            json.dumps(report_data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        lines = [
            f"# Phase 14 Analysis Report — `{run_dir.name}`",
            "",
            f"- Valid deduplicated episodes: **{len(episodes)}** (logged errors: {len(errors)})",
            "",
            "## 1. Transfer Mother Scenarios (Primary Equal-Weighted Metric)",
            "",
            "| Arm | Episodes | Passes | Equal-Weighted Pass Rate |",
            "|---|---:|---:|---:|",
        ]
        for arm in ALL_PHASE14_ARMS:
            info = transfer["arms"][arm]
            eq = info["equal_weighted_pass_rate"]
            eq_str = f"{eq:.4f}" if eq is not None else "N/A"
            lines.append(f"| `{arm}` | {info['episodes']} | {info['raw_passes']} | {eq_str} |")
        cmp = transfer["comparisons"]
        lines.extend(
            [
                "",
                f"- **F − D** = `{cmp['F_minus_D']}` | **E − B** = `{cmp['E_minus_B']}` | **F − E** = `{cmp['F_minus_E']}` | **D − B** = `{cmp['D_minus_B']}`",
                f"- Exploratory DiD `(F−D) − (E−B)` = `{cmp['did_F_minus_D_vs_E_minus_B']}`",
                "",
                "## 2. Old 8 Hard Scenarios (`seed 2`) & Check Conditions",
                "",
                "| Slice | B_notes | D_exec | E_tools | F_full | F − D | E − B |",
                "|---|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for label, grp in [("All 8 old hard", old_and_check["old_hard_all8"]), ("Excl d421 (7)", old_and_check["old_hard_excl_d421"])]:
            a = grp["arms"]
            c = grp["comparisons"]
            lines.append(
                f"| {label} | {a['B_notes']['passes']}/{a['B_notes']['n']} | "
                f"{a['D_exec']['passes']}/{a['D_exec']['n']} | {a['E_tools']['passes']}/{a['E_tools']['n']} | "
                f"{a['F_full']['passes']}/{a['F_full']['n']} | `{c['F_minus_D']}` | `{c['E_minus_B']}` |"
            )
        (run_dir / "PHASE14_REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    return report_data
