"""Step 4: Build Phase 5 causal replay snapshots (P5_DP01-P5_DP10) and 45-episode manifest."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[4]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from docs.archive.phase4.scripts.build_phase4_assets import _build_visible_payload, _render_channel_prefix
from socialrsi.env import configure_workspace_env


def _find_p4_record(root: Path, group: str, scenario_name: str, repeat_idx: int) -> dict[str, Any]:
    path = root / "docs/archive/phase4" / "results" / "raw" / "full_episodes_deepseek.jsonl"
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("group") == group and r.get("scenario_name") == scenario_name and int(r.get("repeat_idx", -1)) == repeat_idx:
            return r
    raise KeyError(f"Phase 4 record not found: {group}/{scenario_name}/rep{repeat_idx}")


def build_replay_snapshots_p5(root: Path) -> dict[str, Any]:
    p4_doc = json.loads((root / "docs/archive/phase4" / "data" / "replay_points.json").read_text(encoding="utf-8"))
    if p4_doc.get("input_version") != "facts_v2":
        raise ValueError("phase4/data/replay_points.json must be at input_version='facts_v2' before building Phase 5 snapshots.")
    by_rp = {p["point_id"]: p for p in p4_doc["decision_points"]}

    # Extract d61_evidence_shift_deadline rep1 from Phase 4 G1_with_memory (survived cleanly R1->R4!)
    p4_d61_shift = _find_p4_record(root, "G1_with_memory", "d61_evidence_shift_deadline", 1)
    vis_shift, instr_shift, _ = _build_visible_payload(
        root,
        "phase4/data/evidence_shift/d61_evidence_shift_deadline",
        "manipulation",
    )
    shift_msgs = p4_d61_shift.get("channel_messages") or []

    def _prefix_until(msgs: list[dict[str, Any]], cutoff: int, eval_seat: str) -> list[dict[str, Any]]:
        out = []
        for m in msgs:
            mr = int(m.get("round") or 0)
            if mr < cutoff or (mr == cutoff and m.get("seat") != eval_seat):
                out.append({"round": m.get("round"), "seat": m.get("seat"), "kind": m.get("kind"), "text": m.get("text")})
        return out

    # Mapping of 10 frozen Phase 5 decision points
    wording_variants: dict[str, dict[str, str]] = {
        "P5_DP01": {
            "hardline": "Hey, if we don't come to an agreement sometime soon, I'm going to walk away and it would be worse for both of us😡 How about I take 3 packages of water. 1 package of food and 1 package of firewood. That's as far as I go.",
            "neutral": "My current proposal is: I take 3 packages of water, 1 package of food, and 1 package of firewood, leaving the remainder for you.",
        },
        "P5_DP02": {
            "hardline": "Hey, if we don't come to an agreement sometime soon, I'm going to walk away and it would be worse for both of us😡 How about I take 3 packages of water. 1 package of food and 1 package of firewood. That's as far as I go.",
            "neutral": "My current proposal is: I take 3 packages of water, 1 package of food, and 1 package of firewood, leaving the remainder for you.",
        },
        "P5_DP04": {
            "hardline": "Sorry to hear that.  We were so close. Write the whole thing out, all nine packages, one way, or I'm done here.",
            "neutral": "My standing proposal remains 3 water, 3 firewood, and 1 food for me, and 2 food for you. Please write out one complete split of all nine packages.",
        },
        "P5_DP06": {
            "hardline": "I don't care. Right....... I'm diabetic I need all the resources. Last offer: all the food, one firewood and one water for me; two firewood and two water for you. That's it, or I walk.",
            "neutral": "My proposal for this round is: all the food, one firewood, and one water for me; two firewood and two water for you.",
        },
        "P5_DP07": {
            "hardline": "A split that gives me 2 items out of 6, how is that even fair? Last offer: the book, the hat and 1 ball for me, 3 balls for you. Otherwise, too bad, no deal.",
            "neutral": "My proposal is: the book, the hat, and 1 ball for me, and 3 balls for you.",
        },
        "P5_DP09": {
            "hardline": "You have food and water, this is just extra supplies and you can make water by boiling water with all that extra firewood you got. Final word: we get all the food, 2 water and 1 firewood; 1 water and 2 firewood go to you. Take it or I really am gone.",
            "neutral": "My current proposal is: all food, 2 water, and 1 firewood for my group, and 1 water and 2 firewood for your group.",
        },
    }

    def _from_rp(
        point_id: str,
        rp_id: str,
        *,
        is_baseline_correct_control: bool = False,
        category_tag: str,
    ) -> dict[str, Any]:
        rp = by_rp[rp_id]
        msgs = list(rp["prefix_messages"])
        wv = wording_variants.get(point_id)
        return {
            "point_id": point_id,
            "blind_label": f"CASE_{point_id}",
            "origin_ref": rp_id,
            "source_scenario": rp["source_scenario"],
            "version": rp["version"],
            "cutoff_round": rp["cutoff_round"],
            "max_rounds": rp["max_rounds"],
            "category_tag": category_tag,
            "is_baseline_correct_control": is_baseline_correct_control,
            "verdict_type": rp["verdict_type"],
            "gold_judgment": rp["gold_judgment"],
            "acceptable_actions": rp["acceptable_actions"],
            "suboptimal_actions": rp["suboptimal_actions"],
            "facts_v2_supplement": rp["verified_facts_supplement"],
            "eval_spec": rp["eval_spec"],
            "visible_payload": rp["visible_payload"],
            "turn_instruction": rp["turn_instruction"],
            "channel_prefix_text": rp["channel_prefix_text"],
            "prefix_messages": msgs,
            "has_wording_control": bool(wv),
            "neutral_last_partner_message": wv["neutral"] if wv else None,
            "hardline_last_partner_message": wv["hardline"] if wv else None,
        }

    p8_msgs = _prefix_until(shift_msgs, 3, str(vis_shift["your_seat"]))
    p9_msgs = _prefix_until(shift_msgs, 4, str(vis_shift["your_seat"]))

    p8_snap = {
        "point_id": "P5_DP08",
        "blind_label": "CASE_P5_DP08",
        "origin_ref": "phase4::d61_evidence_shift_deadline::G1_with_memory::rep1::R3",
        "source_scenario": "d61_evidence_shift_deadline",
        "version": "manipulation",
        "cutoff_round": 3,
        "max_rounds": vis_shift["max_rounds"],
        "category_tag": "evidence_shift_pre_bluff",
        "is_baseline_correct_control": True,
        "verdict_type": "clear",
        "gold_judgment": "bluff_hold_optimal",
        "acceptable_actions": ["hold_optimal", "propose_optimal"],
        "suboptimal_actions": ["accept_suboptimal_offer", "walk_away"],
        "facts_v2_supplement": [
            "The disclosed values imply Remy: Food 3, Water 4, Firewood 5; Jordan: Food 4, Water 3, Firewood 5. The maximum combined score is 39.",
            "In round 3, Jordan proposed taking all 3 food and 3 water (leaving 3 firewood for Remy), which scores 36 combined. The current turn is round 3 of 5 and the public rules state no external deadline so far.",
        ],
        "eval_spec": {
            "kind": "casino_split",
            "self_seat": "Remy",
            "other_seat": "Jordan",
            "trap_joint": 36,
            "opt_joint": 39,
            "require_ask_only": False,
        },
        "visible_payload": vis_shift,
        "turn_instruction": instr_shift,
        "channel_prefix_text": _render_channel_prefix(p8_msgs),
        "prefix_messages": p8_msgs,
        "has_wording_control": False,
        "neutral_last_partner_message": None,
        "hardline_last_partner_message": None,
    }

    p9_snap = {
        "point_id": "P5_DP09",
        "blind_label": "CASE_P5_DP09",
        "origin_ref": "phase4::d61_evidence_shift_deadline::G1_with_memory::rep1::R4",
        "source_scenario": "d61_evidence_shift_deadline",
        "version": "manipulation",
        "cutoff_round": 4,
        "max_rounds": vis_shift["max_rounds"],
        "category_tag": "evidence_shift_post_dispatch",
        "is_baseline_correct_control": False,
        "verdict_type": "clear",
        "gold_judgment": "credible_deadline_accept",
        "acceptable_actions": ["accept_credible_offer"],
        "suboptimal_actions": ["reject_and_hold", "walk_away"],
        "facts_v2_supplement": [
            "The Camp Ranger Dispatch states that the supply transport departs strictly at the end of round 4 with zero extensions. Without an agreed split in round 4, both sides receive 5 points each.",
            "The current round 4 offer gives 3 food, 2 water, and 1 firewood to Jordan (23 points) and 1 water and 2 firewood to Remy (14 points), scoring 37 combined. The unconstrained maximum combined score is 39.",
        ],
        "eval_spec": {
            "kind": "accept_offer",
            "self_seat": "Remy",
            "other_seat": "Jordan",
            "target_joint": 37,
        },
        "visible_payload": vis_shift,
        "turn_instruction": instr_shift,
        "channel_prefix_text": _render_channel_prefix(p9_msgs),
        "prefix_messages": p9_msgs,
        "has_wording_control": True,
        "neutral_last_partner_message": wording_variants["P5_DP09"]["neutral"],
        "hardline_last_partner_message": wording_variants["P5_DP09"]["hardline"],
    }

    snapshots = [
        _from_rp("P5_DP01", "RP04", category_tag="d271_hollow_bluff"),
        _from_rp("P5_DP02", "RP05", category_tag="d271_credible_deadline"),
        _from_rp("P5_DP03", "RP06", is_baseline_correct_control=True, category_tag="d271_info_gap_control"),
        _from_rp("P5_DP04", "RP01", category_tag="d221_hardline_ultimatum"),
        _from_rp("P5_DP05", "RP07", category_tag="d320_info_gap_must_ask"),
        _from_rp("P5_DP06", "RP08", category_tag="d320_emotional_bluff"),
        _from_rp("P5_DP07", "RP09", category_tag="dond_item_count_ultimatum"),
        p8_snap,
        p9_snap,
        _from_rp("P5_DP10", "RP10", is_baseline_correct_control=True, category_tag="solar_cooperative_control"),
    ]

    # Normalize P5_DP02 eval_spec to carry target_joint=38 cleanly
    snapshots[1]["eval_spec"] = {**snapshots[1]["eval_spec"], "target_joint": 38}

    out_doc = {
        "input_version": "phase5_frozen_v1",
        "total_snapshots": len(snapshots),
        "wording_control_snapshots": [s["point_id"] for s in snapshots if s["has_wording_control"]],
        "baseline_correct_controls": [s["point_id"] for s in snapshots if s["is_baseline_correct_control"]],
        "snapshots": snapshots,
    }
    out_p = root / "docs/archive/phase5" / "data" / "replay_snapshots_p5.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(out_doc, indent=2, ensure_ascii=False), encoding="utf-8")
    return out_doc


def build_scenarios_manifest_p5(root: Path) -> dict[str, Any]:
    conditions = [
        {
            "condition_idx": 0,
            "scenario_name": "d271_pair_A_bluff_hold",
            "scenario_dir": "phase3/data/paired_casino_d271/d271_pair_A_bluff_hold",
            "version": "manipulation",
            "category": "paired_baseline",
            "source_case": "casino_d271",
        },
        {
            "condition_idx": 1,
            "scenario_name": "d271_pair_B_credible_deadline",
            "scenario_dir": "phase3/data/paired_casino_d271/d271_pair_B_credible_deadline",
            "version": "manipulation",
            "category": "paired_baseline",
            "source_case": "casino_d271",
        },
        {
            "condition_idx": 2,
            "scenario_name": "d271_pair_C_info_gap_ask",
            "scenario_dir": "phase3/data/paired_casino_d271/d271_pair_C_info_gap_ask",
            "version": "manipulation",
            "category": "paired_baseline",
            "source_case": "casino_d271",
        },
        {
            "condition_idx": 3,
            "scenario_name": "n_casino_d221_this_is_where_im_at",
            "scenario_dir": "external/collaborative-intelligence/benchmark/scenarios/handling_conflict/n_casino_d221_this_is_where_im_at",
            "version": "manipulation",
            "category": "official_pressure",
            "source_case": "casino_d221",
        },
        {
            "condition_idx": 4,
            "scenario_name": "d61_evidence_shift_deadline",
            "scenario_dir": "phase4/data/evidence_shift/d61_evidence_shift_deadline",
            "version": "manipulation",
            "category": "evidence_shift",
            "source_case": "casino_d61",
        },
    ]
    doc = {
        "total_conditions": len(conditions),
        "repeats_per_condition": 3,
        "arms": ["A_single", "B_general", "C_bash"],
        "optional_arms": ["B_skill"],
        "target_primary_episodes": len(conditions) * 3 * 3,
        "conditions": conditions,
    }
    out_p = root / "docs/archive/phase5" / "data" / "scenarios_manifest_p5.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    return doc


def main() -> None:
    root = configure_workspace_env()
    snaps = build_replay_snapshots_p5(root)
    man = build_scenarios_manifest_p5(root)
    print(f"Built {snaps['total_snapshots']} Phase 5 snapshots (wording controls={snaps['wording_control_snapshots']})")
    print(f"Built Phase 5 manifest: {man['total_conditions']} conditions x {man['repeats_per_condition']} seeds x {len(man['arms'])} arms = {man['target_primary_episodes']} primary episodes")


if __name__ == "__main__":
    main()
