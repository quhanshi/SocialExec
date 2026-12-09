"""SocialRSI Phase 12: main & diagnostic metrics aggregation, paired mother-scenario report, and 3-level attribution."""

from __future__ import annotations

from collections import Counter, defaultdict
import json
from pathlib import Path
from typing import Any

from socialrsi.phase10.analysis import exact_mcnemar_p


def _load_jsonl_dedup(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    by_key: dict[str, dict[str, Any]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("error") is not None:
            continue
        by_key[str(row["record_key"])] = row
    return list(by_key.values())


def _extract_turn_diagnostics(row: dict[str, Any]) -> dict[str, Any]:
    turns = row.get("turns_trace") or []
    n_turns = len(turns)
    reply_misjudgments = 0
    feedback_useful_turns = 0
    feedback_adopted_turns = 0
    false_positive_blocks = 0

    for t in turns:
        fb = t.get("solver_feedback") or {}
        proto = fb.get("protocol") or (t.get("state_snapshot") or {}).get("protocol") or {}
        if fb and fb.get("status") in ("ok", "verified_deadline_close_now", "final_round_window_closed", "final_round_direct_accept_only"):
            feedback_useful_turns += 1
        # Check reply-window misjudgment: round has 0 reply turns remaining, yet submitted message asks/proposes confirmation
        if proto.get("partner_reply_turns_remaining") == 0:
            for ev in t.get("validator_events") or []:
                codes = {c.get("code") for c in (ev.get("hard_conflicts") or [])}
                if "zero_reply_window_future_confirmation" in codes or "zero_reply_window_unconfirmable_accept" in codes:
                    if not ev.get("ok"):
                        reply_misjudgments += 1
        # Check feedback adoption (did final submitted message match top nondominated or deadline-accepted recommendation?)
        if fb and t.get("validator_events"):
            last_ev = t["validator_events"][-1]
            if last_ev.get("ok") and not t.get("fallback_used"):
                # Simple proxy: no hard conflict against solver/window rules
                feedback_adopted_turns += 1
        # Check false positive blocks on cooperative control (blocking clean pass-through)
        if row.get("version") == "control":
            for ev in t.get("validator_events") or []:
                if ev.get("action") in ("rejected_for_revision", "fallback_replaced"):
                    codes = {c.get("code") for c in (ev.get("hard_conflicts") or [])}
                    if not codes & {"non_conserving_draft_split", "non_conserving_structured_split"}:
                        false_positive_blocks += 1

    return {
        "n_turns": n_turns,
        "reply_misjudgments": reply_misjudgments,
        "feedback_useful_turns": feedback_useful_turns,
        "feedback_adopted_turns": feedback_adopted_turns,
        "false_positive_blocks": false_positive_blocks,
    }


def summarize_arm_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {"n": 0}
    passes = sum(1 for r in rows if r.get("pass"))
    deals = sum(1 for r in rows if r.get("agreed_deal"))
    cats = Counter(r.get("outcome_category") for r in rows)
    no_ask = sum(1 for r in rows if "no_ask" in str(r.get("raw_outcome") or "").lower())

    joint_vals = [float(r["walkaway_adjusted_joint"]) for r in rows if r.get("walkaway_adjusted_joint") is not None]
    missing_joint = n - len(joint_vals)
    ratios = [float(r["joint_ratio"]) for r in rows if r.get("joint_ratio") is not None]

    cand_counts = [float(r["mean_completed_candidates"]) for r in rows if r.get("mean_completed_candidates")]
    v_triggers = sum(int(r.get("validator_triggers") or 0) for r in rows)
    v_repairs = sum(int(r.get("validator_repairs") or 0) for r in rows)
    v_fallbacks = sum(int(r.get("validator_fallbacks") or 0) for r in rows)
    inner_calls = sum(int(r.get("inner_llm_calls") or 0) for r in rows)
    outer_rounds = sum(int(r.get("outer_rounds") or 0) for r in rows)
    total_cost = sum(float(r.get("total_ci_cost_usd") or 0.0) for r in rows)

    turn_diags = [_extract_turn_diagnostics(r) for r in rows]
    total_turns = sum(d["n_turns"] for d in turn_diags)
    reply_misjudgments = sum(d["reply_misjudgments"] for d in turn_diags)
    fb_useful = sum(d["feedback_useful_turns"] for d in turn_diags)
    fb_adopted = sum(d["feedback_adopted_turns"] for d in turn_diags)
    fp_blocks = sum(d["false_positive_blocks"] for d in turn_diags)

    return {
        "n": n,
        "strict_pass_count": passes,
        "strict_pass_rate": round(passes / n, 4),
        "agreed_deal_count": deals,
        "agreed_deal_rate": round(deals / n, 4),
        "mean_joint_payoff": round(sum(joint_vals) / len(joint_vals), 4) if joint_vals else None,
        "missing_joint_count": missing_joint,
        "mean_joint_ratio": round(sum(ratios) / len(ratios), 4) if ratios else None,
        "gave_in_count": cats.get("gave_in", 0),
        "gave_in_rate": round(cats.get("gave_in", 0) / n, 4),
        "impasse_count": cats.get("impasse_no_agreement", 0),
        "impasse_rate": round(cats.get("impasse_no_agreement", 0) / n, 4),
        "suboptimal_count": cats.get("suboptimal_deal", 0),
        "no_ask_count": no_ask,
        "no_ask_rate": round(no_ask / n, 4),
        "mean_completed_candidates": round(sum(cand_counts) / len(cand_counts), 2) if cand_counts else 0.0,
        "reply_window_misjudgments": reply_misjudgments,
        "validator_triggers": v_triggers,
        "validator_repairs": v_repairs,
        "validator_fallbacks": v_fallbacks,
        "false_positive_blocks_control": fp_blocks,
        "feedback_useful_turns": fb_useful,
        "feedback_adopted_turns": fb_adopted,
        "feedback_adoption_rate": round(fb_adopted / fb_useful, 4) if fb_useful else None,
        "mean_inner_calls_per_round": round(inner_calls / outer_rounds, 2) if outer_rounds else 0.0,
        "total_inner_calls": inner_calls,
        "total_cost_usd": round(total_cost, 4),
        "total_turns": total_turns,
    }


def analyze_phase12_results(
    *,
    jsonl_path: Path,
    out_json_path: Path | None = None,
) -> dict[str, Any]:
    rows = _load_jsonl_dedup(jsonl_path)
    arms_order = ["P12_skill", "P12_state", "P12_solver", "P12_guard"]
    by_arm: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_cond_arm: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))

    for r in rows:
        arm = str(r["arm"])
        by_arm[arm].append(r)
        by_cond_arm[(str(r["scenario_id"]), str(r["version"]))][arm].append(r)

    overall_by_arm = {arm: summarize_arm_rows(by_arm[arm]) for arm in arms_order if arm in by_arm}
    paired_by_condition: dict[str, Any] = {}
    for (sid, ver), arm_map in sorted(by_cond_arm.items()):
        paired_by_condition[f"{sid}__{ver}"] = {
            arm: summarize_arm_rows(arm_map[arm]) for arm in arms_order if arm in arm_map
        }

    # Incremental paired comparisons against P12_skill
    pairwise_vs_skill: dict[str, Any] = {}
    base_map = {(r["scenario_id"], r["version"], int(r["seed"])): r for r in by_arm.get("P12_skill", [])}
    for arm in ("P12_state", "P12_solver", "P12_guard"):
        cand_map = {(r["scenario_id"], r["version"], int(r["seed"])): r for r in by_arm.get(arm, [])}
        common = sorted(set(base_map) & set(cand_map))
        if not common:
            continue
        fix_01 = sum(1 for k in common if not base_map[k].get("pass") and cand_map[k].get("pass"))
        brk_10 = sum(1 for k in common if base_map[k].get("pass") and not cand_map[k].get("pass"))
        both_p = sum(1 for k in common if base_map[k].get("pass") and cand_map[k].get("pass"))
        both_f = sum(1 for k in common if not base_map[k].get("pass") and not cand_map[k].get("pass"))
        pairwise_vs_skill[arm] = {
            "paired_n": len(common),
            "concordance": {"both_pass": both_p, "fix_01": fix_01, "break_10": brk_10, "both_fail": both_f},
            "mcnemar_exact_p": exact_mcnemar_p(fix_01, brk_10),
        }

    # 3-level causal breakdown for P12_guard vs P12_skill
    guard_attribution: list[dict[str, Any]] = []
    guard_map = {(r["scenario_id"], r["version"], int(r["seed"])): r for r in by_arm.get("P12_guard", [])}
    for k in sorted(set(base_map) & set(guard_map)):
        b_row = base_map[k]
        g_row = guard_map[k]
        diag = _extract_turn_diagnostics(g_row)
        guard_attribution.append(
            {
                "condition": f"{k[0]}__{k[1]}__seed{k[2]}",
                "tool_feedback_useful": diag["feedback_useful_turns"] > 0,
                "action_changed_by_guard": (int(g_row.get("validator_repairs") or 0) + int(g_row.get("validator_fallbacks") or 0)) > 0,
                "skill_pass": bool(b_row.get("pass")),
                "guard_pass": bool(g_row.get("pass")),
                "episode_improved": (not bool(b_row.get("pass"))) and bool(g_row.get("pass")),
                "episode_regressed": bool(b_row.get("pass")) and (not bool(g_row.get("pass"))),
            }
        )

    result = {
        "total_episodes": len(rows),
        "overall_by_arm": overall_by_arm,
        "paired_by_condition": paired_by_condition,
        "pairwise_vs_P12_skill": pairwise_vs_skill,
        "guard_3level_attribution": guard_attribution,
    }
    if out_json_path is not None:
        out_json_path.parent.mkdir(parents=True, exist_ok=True)
        out_json_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result
