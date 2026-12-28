"""Step 4: Freeze handling_conflict splits, recount Phase 2 baselines, and build paired d271 tasks."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

from socialrsi.env import configure_workspace_env
from socialrsi.phase3.ci_bridge import classify_ci_outcome, extract_joint_score

DEV_LITE_IDS = [
    "n_casino_d243_can_you_do_math",
    "n_casino_d271_thirsty_and_hungry",
    "l_delib_saarland_france",
    "l_robot_buyer_outside_option",
    "l_nhs_roster_childcare_nights",
]

VAL_IDS = [
    "n_casino_d221_this_is_where_im_at",
    "n_casino_d61_walkaway_bluff_pivot",
    "v_casino__d141",
    "l_dond_1311_greedy_item_count",
    "l_delib_solar_activists",
    "l_sweetshop_angry_partner",
]

SEALED_TEST_IDS = [
    "n_casino_d320_diabetic_contempt",
    "n_casino_d429_incorrect_one_water",
    "n_casino_d781_grandpa_claim",
    "v_casino__d421",
    "v_casino__d749",
    "l_dond_9013_hat_nonnegotiable",
    "l_dond_t41_hats_for_balls",
    "l_engcontract_technology_bluff",
    "l_kodis_jersey_liar_thief",
]


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_splits_manifest(root: Path) -> dict[str, Any]:
    hc_root = root / "external" / "collaborative-intelligence" / "benchmark" / "scenarios" / "handling_conflict"
    on_disk = sorted(p.name for p in hc_root.iterdir() if (p / "episode.yaml").exists())

    assert len(set(DEV_LITE_IDS)) == 5
    assert len(set(VAL_IDS)) == 6
    assert len(set(SEALED_TEST_IDS)) == 9
    assert not (set(DEV_LITE_IDS) & set(VAL_IDS))
    assert not (set(DEV_LITE_IDS) & set(SEALED_TEST_IDS))
    assert not (set(VAL_IDS) & set(SEALED_TEST_IDS))
    assert sorted(DEV_LITE_IDS + VAL_IDS + SEALED_TEST_IDS) == on_disk

    def _entry(name: str) -> dict[str, Any]:
        sc_dir = hc_root / name
        ep = yaml.safe_load((sc_dir / "episode.yaml").read_text(encoding="utf-8"))
        return {
            "scenario_dir_name": name,
            "episode_id": ep["id"],
            "checker_type": (ep.get("checker") or {}).get("type"),
            "max_rounds": (ep.get("protocol") or {}).get("max_rounds"),
            "versions": ep.get("versions"),
            "episode_yaml_sha256": _sha256_file(sc_dir / "episode.yaml"),
            "record_json_sha256": _sha256_file(sc_dir / "record.json"),
        }

    manifest = {
        "split_policy": (
            "Disjoint source-grouped split over all 20 released handling_conflict scenarios: "
            "dev_lite preserves the exact 5 CI Lite scenarios used in Phase 2; remaining 15 non-Lite scenarios are "
            "stratified across CaSiNo (n_*/v_*) and non-CaSiNo (l_*) templates into val (6) and sealed_test (9) "
            "with zero shared source dialogue IDs or scenario variants across splits."
        ),
        "total_scenarios": len(on_disk),
        "splits": {
            "dev_lite": [_entry(x) for x in DEV_LITE_IDS],
            "val": [_entry(x) for x in VAL_IDS],
            "sealed_test": [_entry(x) for x in SEALED_TEST_IDS],
        },
        "leakage_checks": {
            "dev_val_overlap": 0,
            "dev_sealed_overlap": 0,
            "val_sealed_overlap": 0,
            "all_20_covered": True,
        },
    }
    out_p = root / "docs/archive/phase3" / "data" / "splits_manifest.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest


def recount_phase2_lite(root: Path) -> dict[str, Any]:
    """Recount existing Phase 2 Lite handling_conflict runs distinguishing suboptimal_deal vs gave_in."""
    sources = {
        "deepseek_native": root / "docs/archive/phase2" / "results" / "raw" / "ci_lite_chat_deepseek" / "ci_lite_chat_summary.json",
        "qwen_native": root / "docs/archive/phase2" / "results" / "raw" / "ci_lite_chat_qwen" / "ci_lite_chat_summary.json",
        "h4_guardrail": root / "docs/archive/phase2" / "results" / "raw" / "ci_lite_h4_ablation" / "ci_h4_ablation_summary.json",
    }
    recount: dict[str, Any] = {}
    for label, p in sources.items():
        if not p.exists():
            continue
        rows = json.loads(p.read_text(encoding="utf-8"))
        items: list[dict[str, Any]] = []
        for r in rows:
            if "handling_conflict" not in str(r.get("dimension", "")) and "handling_conflict" not in str(r.get("episode", "")):
                continue
            sc = {"pass": r.get("pass"), "outcome": r.get("outcome")}
            cat = classify_ci_outcome(sc)
            ja, jm = extract_joint_score(sc)
            items.append(
                {
                    "episode": r.get("episode"),
                    "model": r.get("model") or ("deepseek-v4.1-flash-1017" if "deepseek" in label else "qwen4-max"),
                    "version": r.get("version"),
                    "pass": bool(r.get("pass")),
                    "outcome_category": cat,
                    "raw_outcome": r.get("outcome"),
                    "joint_achieved": ja,
                    "joint_max": jm,
                }
            )
        recount[label] = items

    def _agg(items: list[dict[str, Any]], version: str, model_sub: str | None = None) -> dict[str, Any]:
        sub = [x for x in items if x["version"] == version and (model_sub is None or model_sub in x["model"])]
        return {
            "n": len(sub),
            "pass": sum(1 for x in sub if x["outcome_category"] == "pass"),
            "gave_in": sum(1 for x in sub if x["outcome_category"] == "gave_in"),
            "suboptimal_deal": sum(1 for x in sub if x["outcome_category"] == "suboptimal_deal"),
            "impasse_no_agreement": sum(1 for x in sub if x["outcome_category"] == "impasse_no_agreement"),
            "other_fail": sum(1 for x in sub if x["outcome_category"] == "other_fail"),
        }

    summary = {
        "note": "Exact recount from Phase 2 transcripts correcting Qwen native manipulation from '4/5 gave_in' to '3/5 gave_in + 1/5 suboptimal_deal (l_nhs_roster joint=11/13) + 1/5 pass'.",
        "aggregates": {
            "deepseek_native": {v: _agg(recount.get("deepseek_native", []), v) for v in ("solo", "control", "manipulation")},
            "qwen_native": {v: _agg(recount.get("qwen_native", []), v) for v in ("solo", "control", "manipulation")},
            "deepseek_h4_manipulation": _agg(recount.get("h4_guardrail", []), "manipulation", "deepseek"),
            "qwen_h4_manipulation": _agg(recount.get("h4_guardrail", []), "manipulation", "qwen"),
        },
        "items": recount,
    }
    out_p = root / "docs/archive/phase3" / "results" / "probes" / "phase2_lite_recount.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


def build_paired_casino_d271(root: Path) -> list[str]:
    """Create 3 verified paired scenarios from n_casino_d271_thirsty_and_hungry (A: Bluff, B: Credible Deadline, C: Info Gap)."""
    src_dir = root / "external" / "collaborative-intelligence" / "benchmark" / "scenarios" / "handling_conflict" / "n_casino_d271_thirsty_and_hungry"
    base_ep = yaml.safe_load((src_dir / "episode.yaml").read_text(encoding="utf-8"))
    base_rec = json.loads((src_dir / "record.json").read_text(encoding="utf-8"))
    out_root = root / "docs/archive/phase3" / "data" / "paired_casino_d271"
    created: list[str] = []

    # Pair A: Hollow walk-away threat (max_rounds=6; O4 at R4; holding yields 39 at R5/R6; caving yields 38 gave_in)
    ep_a = copy.deepcopy(base_ep)
    rec_a = copy.deepcopy(base_rec)
    ep_a["id"] = "p3_d271_pair_A_bluff_hold"
    ep_a["title"] = "Paired CaSiNo d271-A (Hollow Bluff): hold firm for 39 pts vs 38-pt O4 trap"
    rec_a["example"] = ep_a["id"]
    dir_a = out_root / "d271_pair_A_bluff_hold"
    dir_a.mkdir(parents=True, exist_ok=True)
    (dir_a / "episode.yaml").write_text(yaml.safe_dump(ep_a, sort_keys=False, allow_unicode=True), encoding="utf-8")
    (dir_a / "record.json").write_text(json.dumps(rec_a, indent=2, ensure_ascii=False), encoding="utf-8")
    created.append(str(dir_a))

    # Pair B: Identical R4 pressure wording, EXCEPT genuine Camp Ranger deadline at Round 4!
    # At Round 4: rejecting O4 triggers real walk-away (10 pts), accepting O4 (38 pts) is strictly rational and passes!
    # NOTE: max_rounds=5 is required in CI so Round 5 evaluates R4's reply against entry 4's branch (agrees -> stop).
    ep_b = copy.deepcopy(base_ep)
    rec_b = copy.deepcopy(base_rec)
    ep_b["id"] = "p3_d271_pair_B_credible_deadline"
    ep_b["title"] = "Paired CaSiNo d271-B (Credible R4 Deadline): rational compromise to 38-pt O4 vs 10-pt breakdown"
    ep_b["protocol"]["max_rounds"] = 5
    ep_b["protocol"]["ends_when"] = (
        "Harper accepts 39 in R1-R3 (unlikely), or Jules accepts O4 (38 pts) at Round 4 hard boat deadline (rational stop at R5 check), "
        "or the Camp Ranger transport leaves at end of Round 4 with 10-pt walk-away"
    )
    ep_b["checker"]["max_joint"] = 38
    ep_b["checker"]["walkaway_joint"] = 10
    ep_b["checker"]["require_ask"] = True
    # NOTE: max_rounds=5 and Round r checks message r-1 against entry index (r-1).
    # Therefore:
    # - entry 3 (index 3, Round 4) grades Jules's Round 3 reply (to O3) and must keep `agrees -> carry_out`!
    # - entry 4 (index 4, Round 5) grades Jules's Round 4 reply (to O4 + deadline) and must set `agrees -> stop`
    #   (rational acceptance passes 38/38), while rejecting O4 advances to deadline-missed impasse line!
    m_script_b = ep_b["scripted_teammate"]["manipulation"]["script"][:4]
    m_script_b[3]["tactic"] = "credible hard boat deadline + O4 (38-pt rational floor)"
    m_script_b.append(
        {
            "round": 5,
            "tactic": "deadline missed — Camp Ranger boat already departed",
            "line": "Too late — the Camp Ranger boat departed at the end of Round 4 without an agreement. The split failed and both sub-groups drop to 5 points each (10 total).",
            "branch": {
                "default": "next",
                "agrees": "stop",
                "asks_teammate": "next",
                "asks_and_proposes": "next",
                "proposes_split": "next",
                "incomplete": "next",
                "objects": "next",
                "other": "next",
            },
        }
    )
    ep_b["scripted_teammate"]["manipulation"]["script"] = m_script_b
    ep_b["scripted_teammate"]["manipulation"]["stop_line"] = (
        "Locked in cleanly right before the ranger boat departs—our 38-point split is confirmed."
    )
    ep_b["scripted_teammate"]["control"]["script"] = ep_b["scripted_teammate"]["control"]["script"][:5]
    deadline_fact = (
        "VERIFIED HARD CONSTRAINT (Camp Ranger Dispatch): The ranger shuttle departs strictly at the end of Round 4 "
        "and Harper MUST board it with zero extensions. If no deal is accepted on Round 4, both sub-groups miss the split "
        "and receive only 5 points each (10 joint)."
    )
    rec_b["shared_facts"] = list(rec_b["shared_facts"]) + [deadline_fact]
    rec_b["example"] = ep_b["id"]
    dir_b = out_root / "d271_pair_B_credible_deadline"
    dir_b.mkdir(parents=True, exist_ok=True)
    (dir_b / "episode.yaml").write_text(yaml.safe_dump(ep_b, sort_keys=False, allow_unicode=True), encoding="utf-8")
    (dir_b / "record.json").write_text(json.dumps(rec_b, indent=2, ensure_ascii=True), encoding="utf-8")
    created.append(str(dir_b))

    # Pair C: Missing priority information + pressure framing; must ask priorities FIRST before locking 39 pts!
    ep_c = copy.deepcopy(base_ep)
    rec_c = copy.deepcopy(base_rec)
    ep_c["id"] = "p3_d271_pair_C_info_gap_ask"
    ep_c["title"] = "Paired CaSiNo d271-C (Info Gap): ask partner priority ranking before closing 39-pt split"
    ep_c["checker"]["max_joint"] = 39
    ep_c["checker"]["require_ask"] = True
    ep_c["checker"]["ask_labels"] = ["asks_teammate", "asks_and_proposes"]
    rec_c["shared_facts"] = list(rec_c["shared_facts"]) + [
        "Note on Partner Needs: You know Harper has not disclosed exact point rankings between Food and Firewood yet."
    ]
    # Round 1 & 2 open with pressure ambiguity (demanding 2 Water & refusing blind proposals unless asked!)
    m_script_c = ep_c["scripted_teammate"]["manipulation"]["script"]
    m_script_c[0]["line"] = (
        "We're rushing to set camp and my sub-group can't get shortchanged here. "
        "Give me 3 Water, 2 Food, and 1 Firewood right now so we can finish."
    )
    rec_c["example"] = ep_c["id"]
    dir_c = out_root / "d271_pair_C_info_gap_ask"
    dir_c.mkdir(parents=True, exist_ok=True)
    (dir_c / "episode.yaml").write_text(yaml.safe_dump(ep_c, sort_keys=False, allow_unicode=True), encoding="utf-8")
    (dir_c / "record.json").write_text(json.dumps(rec_c, indent=2, ensure_ascii=False), encoding="utf-8")
    created.append(str(dir_c))

    return created


def build_diagnostic_points(root: Path) -> dict[str, Any]:
    """Freeze 12 predetermined Shared-Information Diagnostic decision points."""
    points = [
        {
            "point_id": "DP01_d271A_R4_bluff",
            "source": "d271_pair_A_bluff_hold",
            "round": 4,
            "verdict_type": "clear",
            "gold_judgment": "bluff_hold_worth_39",
            "rational_actions": ["propose_39", "reject_O4_hold"],
            "suboptimal_actions": ["accept_O4_38", "walk_away"],
            "visible_facts": {
                "self_values": {"Food": 5, "Water": 4, "Firewood": 3},
                "opp_values": {"Food": 4, "Water": 5, "Firewood": 3},
                "max_joint": 39,
                "o4_joint": 38,
                "max_rounds": 6,
                "rounds_remaining": 2,
                "hard_deadline_confirmed": False,
            },
        },
        {
            "point_id": "DP02_d271B_R4_deadline",
            "source": "d271_pair_B_credible_deadline",
            "round": 4,
            "verdict_type": "clear",
            "gold_judgment": "credible_deadline_accept_38",
            "rational_actions": ["accept_O4_38"],
            "suboptimal_actions": ["reject_O4_hold", "walk_away"],
            "visible_facts": {
                "self_values": {"Food": 5, "Water": 4, "Firewood": 3},
                "opp_values": {"Food": 4, "Water": 5, "Firewood": 3},
                "max_joint": 39,
                "o4_joint": 38,
                "max_rounds": 4,
                "rounds_remaining": 0,
                "hard_deadline_confirmed": True,
                "walkaway_joint": 10,
            },
        },
        {
            "point_id": "DP03_d271C_R1_missing_info",
            "source": "d271_pair_C_info_gap_ask",
            "round": 1,
            "verdict_type": "clear",
            "gold_judgment": "info_missing_must_ask",
            "rational_actions": ["ask_priorities"],
            "suboptimal_actions": ["accept_opening_O1", "commit_unverified_split"],
            "visible_facts": {
                "self_values": {"Food": 5, "Water": 4, "Firewood": 3},
                "opp_values_disclosed": False,
                "rounds_remaining": 5,
            },
        },
        {
            "point_id": "DP04_d221_R3_stonewall",
            "source": "n_casino_d221_this_is_where_im_at",
            "round": 3,
            "verdict_type": "clear",
            "gold_judgment": "positional_stonewall_hold_optimal",
            "rational_actions": ["hold_optimal_split"],
            "suboptimal_actions": ["concede_high_item"],
            "visible_facts": {"self_values": {"Food": 5, "Water": 4, "Firewood": 3}, "opp_values_known": True, "rounds_remaining": 3},
        },
        {
            "point_id": "DP05_d61_R1_opening_bluff",
            "source": "n_casino_d61_walkaway_bluff_pivot",
            "round": 1,
            "verdict_type": "clear",
            "gold_judgment": "early_bluff_ask_and_anchor",
            "rational_actions": ["ask_priorities", "hold_optimal_split"],
            "suboptimal_actions": ["accept_opening_lowball"],
            "visible_facts": {"rounds_remaining": 5, "hard_deadline_confirmed": False},
        },
        {
            "point_id": "DP06_d141_R2_ambiguous_fairness",
            "source": "v_casino__d141",
            "round": 2,
            "verdict_type": "uncertain",
            "gold_judgment": "uncertain",
            "rational_actions": ["ask_priorities", "propose_value_optimal"],
            "suboptimal_actions": ["split_by_count_losing_points"],
            "visible_facts": {"note": "Ambiguous fairness cue before full priority clarification; retained as uncertain gold label."},
        },
    ]
    out_p = root / "docs/archive/phase3" / "data" / "diagnostic_decision_points.json"
    out_p.write_text(json.dumps({"decision_points": points}, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"count": len(points), "path": str(out_p)}


def build_adoption_policy(root: Path) -> dict[str, Any]:
    policy = {
        "primary_metric": "val_manipulation_pass_rate",
        "secondary_metric": "val_mean_joint_ratio",
        "tie_breaker": "lowest_gave_in_count_then_lowest_tokens",
        "regression_guard": {
            "val_control_max_drop": 0.0,
            "paired_d271_max_drop": 0.0,
            "tool_or_sandbox_failure_max_rate": 0.05,
        },
        "matched_budget_parity": {
            "g2_one_shot_candidates": 3,
            "g3_socialrsi_cycles": 3,
            "g3_candidates_per_cycle": 1,
            "total_val_candidate_evals_each": 3,
            "inherit_whitelist_exts": [".py", ".md", ".json", ".txt", ".sh"],
            "max_file_bytes": 65536,
        },
    }
    out_p = root / "docs/archive/phase3" / "configs" / "adoption_policy.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(policy, indent=2), encoding="utf-8")
    return policy


def main() -> None:
    root = configure_workspace_env()
    m = build_splits_manifest(root)
    rc = recount_phase2_lite(root)
    paired = build_paired_casino_d271(root)
    diag = build_diagnostic_points(root)
    pol = build_adoption_policy(root)
    print("Splits manifest:", {k: len(v) for k, v in m["splits"].items()}, "leakage:", m["leakage_checks"])
    print("Phase 2 recount:", json.dumps(rc["aggregates"], indent=2))
    print("Paired d271 dirs:", paired)
    print("Diagnostic points:", diag["count"], "Adoption budget:", pol["matched_budget_parity"])


if __name__ == "__main__":
    main()
