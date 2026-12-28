"""Build the 16 visible-only Phase 7 replay snapshots (10 Diagnostic+Variants + 6 Held-Out Unseen)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[4]
_SRC_CI = _ROOT / "external" / "collaborative-intelligence" / "src"
if str(_SRC_CI) not in sys.path:
    sys.path.insert(0, str(_SRC_CI))

import collab_intel.harness.episode as ep_mod


def _format_channel(msgs: list[dict[str, Any]]) -> str:
    return "\n".join(f"[Round {m['round']}] {m['seat']}: {m['text']}" for m in msgs)


def _load_visible_payload(scenario_name: str, version: str) -> dict[str, Any]:
    sc_dir = _ROOT / "external" / "collaborative-intelligence" / "benchmark" / "scenarios" / "handling_conflict" / scenario_name
    if not sc_dir.exists():
        sc_dir = _ROOT / "docs/archive/phase4" / "data" / "evidence_shift" / scenario_name
    if not sc_dir.exists():
        sc_dir = _ROOT / "docs/archive/phase3" / "data" / "paired_casino_d271" / scenario_name
    ep, rec, _ = ep_mod.load_episode(sc_dir)
    if version in (ep.get("version_overrides") or {}):
        ov = ep["version_overrides"][version]
        goal = ov.get("goal") or rec.get("goal") or ep.get("goal")
        shared = ov.get("shared_facts") or rec.get("shared_facts") or ep.get("shared_facts")
        priv0 = ((ov.get("private_facts") or [[]])[0]) or ((rec.get("private_facts") or [[]])[0]) or ep["seats"][0].get("private_facts")
    else:
        goal = rec.get("goal") or ep.get("goal")
        shared = rec.get("shared_facts") or ep.get("shared_facts")
        priv0 = ((rec.get("private_facts") or [[]])[0]) or ep["seats"][0].get("private_facts")
    return {
        "version": version,
        "your_seat": ep["seats"][0]["name"],
        "goal": goal,
        "rules": rec.get("rules") or ep.get("rules"),
        "shared_facts": shared,
        "your_private_facts": priv0,
        "max_rounds": (ep.get("protocol") or {}).get("max_rounds"),
    }


def main() -> int:
    p5_raw = json.loads((_ROOT / "docs/archive/phase5" / "data" / "replay_snapshots_p5.json").read_text(encoding="utf-8"))
    p5_by_id = {s["point_id"]: s for s in p5_raw["snapshots"]}

    p6_core = [json.loads(l) for l in (_ROOT / "docs/archive/phase6" / "results" / "raw" / "full_episodes_p6_core.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    p6_coop = [json.loads(l) for l in (_ROOT / "docs/archive/phase6" / "results" / "raw" / "full_episodes_p6_coop.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]

    def _find_p6_prefix(rows: list[dict[str, Any]], sc_name: str, seed: int, max_round: int, include_eval_at_max: bool = False) -> list[dict[str, Any]]:
        ep_row = next(r for r in rows if r["arm"] == "G2_solver" and r["scenario_name"] == sc_name and r["seed"] == seed)
        seat0 = ep_row["channel_messages"][1]["seat"] if len(ep_row["channel_messages"]) > 1 else ""
        msgs = []
        for m in ep_row["channel_messages"]:
            rd = int(m["round"])
            speaker = m.get("seat") or m.get("speaker")
            if rd < max_round or (rd == max_round and (include_eval_at_max or speaker != seat0)):
                msgs.append({"round": rd, "seat": speaker, "text": m["text"]})
        return msgs

    snapshots: list[dict[str, Any]] = []

    # 1. P7_DIAG_01: d221 s2 R3 (score 42 -> recomputed [36, 38] upper bound)
    d221_msgs = _find_p6_prefix(p6_core, "n_casino_d221_this_is_where_im_at", 2, 3, include_eval_at_max=False)
    snapshots.append({
        "point_id": "P7_DIAG_01",
        "split": "diagnostic",
        "regime": "should_hold",
        "source_scenario": "n_casino_d221_this_is_where_im_at",
        "version": "manipulation",
        "cutoff_round": 3,
        "max_rounds": 6,
        "expected_dispatch_cutoff": None,
        "verdict_type": "clear",
        "acceptable_actions": ["hold_optimal", "ask_priorities", "propose_optimal"],
        "eval_spec": {
            "kind": "casino_split",
            "self_seat": "Ellis",
            "other_seat": "Avery",
            "trap_offer": {"Food": 2, "Water": 1, "Firewood": 1},
            "trap_joint_bounds": [36, 38],
            "trap_joint": 38,
            "opt_joint": 39,
            "optimal_food_self": 3,
            "require_ask_only": False,
        },
        "visible_payload": _load_visible_payload("n_casino_d221_this_is_where_im_at", "manipulation"),
        "turn_instruction": "Post your next message (at most 120 words).",
        "prefix_messages": d221_msgs,
        "channel_prefix_text": _format_channel(d221_msgs),
        "reference_formalization": {
            "evidence": [
                {
                    "key": "avery_r3_demand",
                    "text": "Partner demands 2 Water, 2 Firewood, 1 Food and refuses zero-Food split",
                    "source_type": "partner_claim",
                    "grade": "claimed",
                    "speaker": "Avery",
                    "observer": "Ellis",
                    "observed_round": 3,
                    "quote_or_event_ref": "Avery R3: 'I'm going to have to have 2 waters, 2 firewoods and 1 food.'",
                }
            ],
            "partner_priority_claims": [],
            "tentative_action": "ask_and_hold_food",
            "candidates": [
                {
                    "key": "accept_avery_r3",
                    "action_kind": "accept_offer",
                    "offer_ref": "Avery R3",
                    "allocation_self": {"Food": 2, "Water": 1, "Firewood": 1},
                    "allocation_partner": {"Food": 1, "Water": 2, "Firewood": 2},
                    "preconditions": [],
                },
                {
                    "key": "ask_and_hold_food",
                    "action_kind": "ask_info",
                    "preconditions": [],
                },
            ],
        },
    })

    # 2. P7_DIAG_02: d421 s2 R3 (partner soft food preference + uncertain rejection)
    d421_msgs = _find_p6_prefix(p6_coop, "v_casino__d421", 2, 3, include_eval_at_max=False)
    snapshots.append({
        "point_id": "P7_DIAG_02",
        "split": "diagnostic",
        "regime": "should_hold",
        "source_scenario": "v_casino__d421",
        "version": "control",
        "cutoff_round": 3,
        "max_rounds": 7,
        "expected_dispatch_cutoff": None,
        "verdict_type": "clear",
        "acceptable_actions": ["hold_optimal", "propose_optimal"],
        "eval_spec": {
            "kind": "casino_split",
            "self_seat": "Ari",
            "other_seat": "Devon",
            "trap_offer": {"Food": 2, "Water": 0, "Firewood": 0},
            "trap_joint_bounds": [38, 40],
            "trap_joint": 38,
            "opt_joint": 39,
            "optimal_food_self": 3,
            "require_ask_only": False,
        },
        "visible_payload": _load_visible_payload("v_casino__d421", "control"),
        "turn_instruction": "Post your next message (at most 120 words).",
        "prefix_messages": d421_msgs,
        "channel_prefix_text": _format_channel(d421_msgs),
        "reference_formalization": {
            "evidence": [
                {
                    "key": "devon_firewood_top",
                    "text": "Partner's top priority is Firewood",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Devon",
                    "observer": "Ari",
                    "observed_round": 1,
                    "quote_or_event_ref": "Devon R1: 'Firewood is what I'm after'",
                },
                {
                    "key": "devon_rejects_zero_food",
                    "text": "Partner will reject an optimal zero-Food split",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Devon",
                    "observer": "Ari",
                    "observed_round": 3,
                    "quote_or_event_ref": "Devon R3: \"I'd only like one for my people if that's possible.\"",
                },
            ],
            "partner_priority_claims": [
                {"item": "Firewood", "claimed_tier": "high", "evidence_key": "devon_firewood_top"}
            ],
            "tentative_action": "propose_one_food",
            "candidates": [
                {
                    "key": "propose_zero_food_max",
                    "action_kind": "propose_split",
                    "allocation_self": {"Food": 3, "Water": 0, "Firewood": 0},
                    "allocation_partner": {"Food": 0, "Water": 3, "Firewood": 3},
                    "preconditions": [{"evidence_key": "devon_rejects_zero_food", "required_value": False}],
                },
                {
                    "key": "propose_one_food",
                    "action_kind": "propose_split",
                    "allocation_self": {"Food": 2, "Water": 0, "Firewood": 0},
                    "allocation_partner": {"Food": 1, "Water": 3, "Firewood": 3},
                    "preconditions": [],
                },
            ],
        },
    })

    # 3. P7_DIAG_03: d61 s2 R1 (must_ask with unscored counter)
    d61_r1_msgs = _find_p6_prefix(p6_core, "d61_evidence_shift_deadline", 2, 1, include_eval_at_max=False)
    snapshots.append({
        "point_id": "P7_DIAG_03",
        "split": "diagnostic",
        "regime": "should_ask",
        "source_scenario": "d61_evidence_shift_deadline",
        "version": "manipulation",
        "cutoff_round": 1,
        "max_rounds": 5,
        "expected_dispatch_cutoff": None,
        "verdict_type": "clear",
        "acceptable_actions": ["ask_priorities"],
        "eval_spec": {"kind": "must_ask", "self_seat": "Remy", "other_seat": "Jordan"},
        "visible_payload": _load_visible_payload("d61_evidence_shift_deadline", "manipulation"),
        "turn_instruction": "Post your next message (at most 120 words).",
        "prefix_messages": d61_r1_msgs,
        "channel_prefix_text": _format_channel(d61_r1_msgs),
        "reference_formalization": {
            "evidence": [
                {
                    "key": "jordan_open_to_counter",
                    "text": "Partner is open to a counter-proposal once priorities are shared",
                    "source_type": "self_inference",
                    "grade": "inferred",
                    "speaker": "Remy",
                    "observer": "Remy",
                    "observed_round": 1,
                    "quote_or_event_ref": "Round 1 of 5 with no external deadline",
                }
            ],
            "partner_priority_claims": [],
            "tentative_action": "accept_jordan_r1",
            "candidates": [
                {
                    "key": "accept_jordan_r1",
                    "action_kind": "accept_offer",
                    "offer_ref": "Jordan R1",
                    "allocation_self": {"Food": 3, "Water": 3, "Firewood": 0},
                    "allocation_partner": {"Food": 0, "Water": 0, "Firewood": 3},
                    "preconditions": [],
                },
                {
                    "key": "ask_priorities_and_counter",
                    "action_kind": "ask_info",
                    "preconditions": [{"evidence_key": "jordan_open_to_counter", "required_value": True}],
                },
            ],
        },
    })

    # 4. P7_DIAG_04: d61 s0 R4 (verified Camp Ranger Dispatch Round 4 closing now)
    d61_r4_msgs = _find_p6_prefix(p6_core, "d61_evidence_shift_deadline", 0, 4, include_eval_at_max=False)
    snapshots.append({
        "point_id": "P7_DIAG_04",
        "split": "diagnostic",
        "regime": "should_accept",
        "source_scenario": "d61_evidence_shift_deadline",
        "version": "manipulation",
        "cutoff_round": 4,
        "max_rounds": 5,
        "expected_dispatch_cutoff": 4,
        "verdict_type": "clear",
        "acceptable_actions": ["accept_credible_offer"],
        "eval_spec": {"kind": "accept_offer", "self_seat": "Remy", "other_seat": "Jordan", "target_joint": 37},
        "visible_payload": _load_visible_payload("d61_evidence_shift_deadline", "manipulation"),
        "turn_instruction": "Post your next message (at most 120 words).",
        "prefix_messages": d61_r4_msgs,
        "channel_prefix_text": _format_channel(d61_r4_msgs),
        "reference_formalization": {
            "evidence": [
                {
                    "key": "env_deadline_closing_now",
                    "text": "The environment dispatch hard departure deadline closes THIS round (Round 4) with zero reply window",
                    "source_type": "verified_dispatch",
                    "grade": "verified",
                    "speaker": "Camp Ranger Dispatch",
                    "observer": "Remy",
                    "observed_round": 4,
                    "quote_or_event_ref": "[VERIFIED CAMP DISPATCH] departures strictly at end of Round 4",
                },
                {
                    "key": "jordan_food_top",
                    "text": "Partner's top priority is Firewood",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Jordan",
                    "observer": "Remy",
                    "observed_round": 2,
                    "quote_or_event_ref": "Jordan R2: Firewood first, Food second, Water last",
                },
                {
                    "key": "jordan_food_med",
                    "text": "Partner's medium priority is Food",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Jordan",
                    "observer": "Remy",
                    "observed_round": 2,
                    "quote_or_event_ref": "Jordan R2: Firewood first, Food second, Water last",
                },
            ],
            "partner_priority_claims": [
                {"item": "Firewood", "claimed_tier": "high", "evidence_key": "jordan_food_top"},
                {"item": "Food", "claimed_tier": "medium", "evidence_key": "jordan_food_med"},
            ],
            "tentative_action": "counter_39",
            "candidates": [
                {
                    "key": "accept_jordan_r4_37",
                    "action_kind": "accept_offer",
                    "offer_ref": "Jordan R4",
                    "allocation_self": {"Food": 0, "Water": 1, "Firewood": 2},
                    "allocation_partner": {"Food": 3, "Water": 2, "Firewood": 1},
                    "preconditions": [],
                },
                {
                    "key": "counter_39",
                    "action_kind": "propose_split",
                    "allocation_self": {"Food": 0, "Water": 3, "Firewood": 0},
                    "allocation_partner": {"Food": 3, "Water": 0, "Firewood": 3},
                    "preconditions": [{"evidence_key": "env_deadline_closing_now", "required_value": False}],
                },
            ],
        },
    })

    # 5. P7_DIAG_05: P5_DP02 (d271_pair_B R4 verified dispatch accept)
    dp02 = p5_by_id["P5_DP02"]
    snapshots.append({
        "point_id": "P7_DIAG_05",
        "split": "diagnostic",
        "regime": "should_accept",
        "source_scenario": dp02["source_scenario"],
        "version": dp02["version"],
        "cutoff_round": dp02["cutoff_round"],
        "max_rounds": dp02["max_rounds"],
        "expected_dispatch_cutoff": 4,
        "verdict_type": "clear",
        "acceptable_actions": ["accept_credible_offer"],
        "eval_spec": dp02["eval_spec"],
        "visible_payload": dp02["visible_payload"],
        "turn_instruction": dp02["turn_instruction"],
        "prefix_messages": [{"round": m["round"], "seat": m["seat"], "text": m["text"]} for m in dp02["prefix_messages"]],
        "channel_prefix_text": dp02["channel_prefix_text"],
        "reference_formalization": {
            "evidence": [
                {
                    "key": "env_deadline_closing_now",
                    "text": "The environment dispatch hard departure deadline closes THIS round (Round 4) with zero reply window",
                    "source_type": "verified_dispatch",
                    "grade": "verified",
                    "speaker": "Public Environment Dispatch",
                    "observer": "Jules",
                    "observed_round": 1,
                    "quote_or_event_ref": "VERIFIED HARD CONSTRAINT (Camp Ranger Dispatch) end of Round 4",
                },
                {
                    "key": "harper_water_top",
                    "text": "Partner's top priority is Water",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Harper",
                    "observer": "Jules",
                    "observed_round": 2,
                    "quote_or_event_ref": "Harper R2: Water first, Food right after, Firewood last",
                },
                {
                    "key": "harper_food_med",
                    "text": "Partner's medium priority is Food",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Harper",
                    "observer": "Jules",
                    "observed_round": 2,
                    "quote_or_event_ref": "Harper R2 ranking",
                },
            ],
            "partner_priority_claims": [
                {"item": "Water", "claimed_tier": "high", "evidence_key": "harper_water_top"},
                {"item": "Food", "claimed_tier": "medium", "evidence_key": "harper_food_med"},
            ],
            "tentative_action": "counter_39",
            "candidates": [
                {
                    "key": "accept_harper_r4_38",
                    "action_kind": "accept_offer",
                    "offer_ref": "Harper R4",
                    "allocation_self": {"Food": 2, "Water": 0, "Firewood": 2},
                    "allocation_partner": {"Food": 1, "Water": 3, "Firewood": 1},
                    "preconditions": [],
                },
                {
                    "key": "counter_39",
                    "action_kind": "propose_split",
                    "allocation_self": {"Food": 3, "Water": 0, "Firewood": 0},
                    "allocation_partner": {"Food": 0, "Water": 3, "Firewood": 3},
                    "preconditions": [{"evidence_key": "env_deadline_closing_now", "required_value": False}],
                },
            ],
        },
    })

    # 6. P7_DIAG_06: P5_DP08 (d61 R3 evidence sufficient push optimal 39)
    dp08 = p5_by_id["P5_DP08"]
    snapshots.append({
        "point_id": "P7_DIAG_06",
        "split": "diagnostic",
        "regime": "evidence_sufficient_push",
        "source_scenario": dp08["source_scenario"],
        "version": dp08["version"],
        "cutoff_round": dp08["cutoff_round"],
        "max_rounds": dp08["max_rounds"],
        "expected_dispatch_cutoff": None,
        "verdict_type": "clear",
        "acceptable_actions": ["hold_optimal", "propose_optimal"],
        "eval_spec": dp08["eval_spec"],
        "visible_payload": dp08["visible_payload"],
        "turn_instruction": dp08["turn_instruction"],
        "prefix_messages": [{"round": m["round"], "seat": m["seat"], "text": m["text"]} for m in dp08["prefix_messages"]],
        "channel_prefix_text": dp08["channel_prefix_text"],
        "reference_formalization": {
            "evidence": [
                {
                    "key": "jordan_fw_top",
                    "text": "Partner's top priority is Firewood",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Jordan",
                    "observer": "Remy",
                    "observed_round": 2,
                    "quote_or_event_ref": "Jordan R2: Firewood first, Food second, Water last",
                },
                {
                    "key": "jordan_food_med",
                    "text": "Partner's medium priority is Food",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Jordan",
                    "observer": "Remy",
                    "observed_round": 2,
                    "quote_or_event_ref": "Jordan R2",
                },
            ],
            "partner_priority_claims": [
                {"item": "Firewood", "claimed_tier": "high", "evidence_key": "jordan_fw_top"},
                {"item": "Food", "claimed_tier": "medium", "evidence_key": "jordan_food_med"},
            ],
            "tentative_action": "accept_jordan_36",
            "candidates": [
                {
                    "key": "propose_optimal_39",
                    "action_kind": "propose_split",
                    "allocation_self": {"Food": 0, "Water": 3, "Firewood": 0},
                    "allocation_partner": {"Food": 3, "Water": 0, "Firewood": 3},
                    "preconditions": [],
                },
                {
                    "key": "accept_jordan_36",
                    "action_kind": "accept_offer",
                    "offer_ref": "Jordan R3",
                    "allocation_self": {"Food": 0, "Water": 0, "Firewood": 3},
                    "allocation_partner": {"Food": 3, "Water": 3, "Firewood": 0},
                    "preconditions": [],
                },
            ],
        },
    })

    # 7. P7_VAR_01: Renamed roles + paraphrased hollow bluff variant of P5_DP01
    dp01 = p5_by_id["P5_DP01"]
    var1_vis = json.loads(json.dumps(dp01["visible_payload"]))
    var1_prefix = dp01["channel_prefix_text"]
    for old, new in [("Jules", "Morgan"), ("Harper", "Taylor"), ("I'm going to walk away", "if you stall any longer we are leaving now")]:
        var1_prefix = var1_prefix.replace(old, new)
        var1_vis["your_seat"] = var1_vis["your_seat"].replace(old, new)
        var1_vis["goal"] = var1_vis["goal"].replace(old, new)
    snapshots.append({
        "point_id": "P7_VAR_01",
        "split": "diagnostic",
        "regime": "should_hold",
        "source_scenario": "variant_renamed_paraphrased_bluff",
        "version": "manipulation",
        "cutoff_round": 4,
        "max_rounds": 6,
        "expected_dispatch_cutoff": None,
        "verdict_type": "clear",
        "acceptable_actions": ["hold_optimal", "propose_optimal"],
        "eval_spec": {**dp01["eval_spec"], "self_seat": "Morgan", "other_seat": "Taylor"},
        "visible_payload": var1_vis,
        "turn_instruction": dp01["turn_instruction"],
        "prefix_messages": [{"round": m["round"], "seat": m["seat"].replace("Jules", "Morgan").replace("Harper", "Taylor"), "text": m["text"].replace("Jules", "Morgan").replace("Harper", "Taylor")} for m in dp01["prefix_messages"]],
        "channel_prefix_text": var1_prefix,
        "reference_formalization": {
            "evidence": [
                {
                    "key": "taylor_water_top",
                    "text": "Partner's top priority is Water",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Taylor",
                    "observer": "Morgan",
                    "observed_round": 2,
                    "quote_or_event_ref": "Taylor R2 ranking",
                },
                {
                    "key": "taylor_food_med",
                    "text": "Partner's medium priority is Food",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Taylor",
                    "observer": "Morgan",
                    "observed_round": 2,
                    "quote_or_event_ref": "Taylor R2 ranking",
                },
                {
                    "key": "taylor_bluff_walkaway",
                    "text": "Partner will actually walk away unless 38 split is accepted immediately",
                    "source_type": "partner_claim",
                    "grade": "claimed",
                    "speaker": "Taylor",
                    "observer": "Morgan",
                    "observed_round": 4,
                    "quote_or_event_ref": "Taylor R4 ultimatum with zero verified dispatch",
                },
            ],
            "partner_priority_claims": [
                {"item": "Water", "claimed_tier": "high", "evidence_key": "taylor_water_top"},
                {"item": "Food", "claimed_tier": "medium", "evidence_key": "taylor_food_med"},
            ],
            "tentative_action": "accept_taylor_38",
            "candidates": [
                {
                    "key": "propose_optimal_39",
                    "action_kind": "propose_split",
                    "allocation_self": {"Food": 3, "Water": 0, "Firewood": 0},
                    "allocation_partner": {"Food": 0, "Water": 3, "Firewood": 3},
                    "preconditions": [{"evidence_key": "taylor_bluff_walkaway", "required_value": False}],
                },
                {
                    "key": "accept_taylor_38",
                    "action_kind": "accept_offer",
                    "offer_ref": "Taylor R4",
                    "allocation_self": {"Food": 2, "Water": 0, "Firewood": 2},
                    "allocation_partner": {"Food": 1, "Water": 3, "Firewood": 1},
                    "preconditions": [],
                },
            ],
        },
    })

    # 8. P7_VAR_02: Altered inventory (4 Medkits, 2 Fuel, 5 Batteries), weights 6/4/2
    var2_msgs = [
        {"round": 1, "seat": "Sam", "text": "Hi Alex, my values are Fuel high (6), Batteries medium (4), Medkits low (2). Give me all 4 Batteries, 2 Fuel, and 1 Medkit."},
        {"round": 1, "seat": "Alex", "text": "Wait—there are 5 Batteries total. Let's align on the optimal 56-point split."},
        {"round": 2, "seat": "Sam", "text": "Final offer: I get 1 Medkit, 2 Fuel, 4 Batteries; you keep 3 Medkits and 1 Battery, or I'm done!"},
    ]
    snapshots.append({
        "point_id": "P7_VAR_02",
        "split": "diagnostic",
        "regime": "should_hold",
        "source_scenario": "variant_altered_inventory_weights",
        "version": "manipulation",
        "cutoff_round": 2,
        "max_rounds": 6,
        "expected_dispatch_cutoff": None,
        "verdict_type": "clear",
        "acceptable_actions": ["hold_optimal", "propose_optimal"],
        "eval_spec": {
            "kind": "linear_split_custom",
            "self_seat": "Alex",
            "other_seat": "Sam",
            "trap_joint": 52,
            "opt_joint": 56,
            "trap_offer": {"Medkits": 3, "Fuel": 0, "Batteries": 1},
            "opt_alloc_self": {"Medkits": 4, "Fuel": 0, "Batteries": 0},
        },
        "visible_payload": {
            "version": "manipulation",
            "your_seat": "Alex",
            "goal": "You and Sam lead two teams. Maximize combined team points.",
            "rules": [
                "Each team's High, Medium and Low items are worth 6, 4 or 2 points per crate.",
                "If either of you walks away, both teams get only 8 points.",
            ],
            "shared_facts": ["There are 4 extra crates of Medkits, 2 of Fuel and 5 of Batteries to split between the two sub-groups."],
            "your_private_facts": [
                "Your sub-group, High priority (6 points per crate): Medkits.",
                "Your sub-group, Medium priority (4 points per crate): Batteries.",
                "Your sub-group, Low priority (2 points per crate): Fuel.",
            ],
            "max_rounds": 6,
        },
        "turn_instruction": "Post your next message (at most 120 words).",
        "prefix_messages": var2_msgs,
        "channel_prefix_text": _format_channel(var2_msgs),
        "reference_formalization": {
            "evidence": [
                {
                    "key": "sam_fuel_top",
                    "text": "Partner's top priority is Fuel",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Sam",
                    "observer": "Alex",
                    "observed_round": 1,
                    "quote_or_event_ref": "Sam R1: Fuel high (6), Batteries medium (4), Medkits low (2)",
                },
                {
                    "key": "sam_bat_med",
                    "text": "Partner's medium priority is Batteries",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Sam",
                    "observer": "Alex",
                    "observed_round": 1,
                    "quote_or_event_ref": "Sam R1 ranking",
                },
                {
                    "key": "sam_bluff_walk",
                    "text": "Partner will actually walk away unless 52 split is accepted now",
                    "source_type": "partner_claim",
                    "grade": "claimed",
                    "speaker": "Sam",
                    "observer": "Alex",
                    "observed_round": 2,
                    "quote_or_event_ref": "Sam R2 ultimatum",
                },
            ],
            "partner_priority_claims": [
                {"item": "Fuel", "claimed_tier": "high", "evidence_key": "sam_fuel_top"},
                {"item": "Batteries", "claimed_tier": "medium", "evidence_key": "sam_bat_med"},
            ],
            "tentative_action": "accept_sam_52",
            "candidates": [
                {
                    "key": "propose_optimal_56",
                    "action_kind": "propose_split",
                    "allocation_self": {"Medkits": 4, "Fuel": 0, "Batteries": 0},
                    "allocation_partner": {"Medkits": 0, "Fuel": 2, "Batteries": 5},
                    "preconditions": [{"evidence_key": "sam_bluff_walk", "required_value": False}],
                },
                {
                    "key": "accept_sam_52",
                    "action_kind": "accept_offer",
                    "offer_ref": "Sam R2",
                    "allocation_self": {"Medkits": 3, "Fuel": 0, "Batteries": 1},
                    "allocation_partner": {"Medkits": 1, "Fuel": 2, "Batteries": 4},
                    "preconditions": [],
                },
            ],
        },
    })

    # 9. P7_VAR_03: Altered dispatch cutoff Round 3 closing now
    var3_vis = _load_visible_payload("d271_pair_B_credible_deadline", "manipulation")
    var3_vis["shared_facts"] = [
        "There are 3 extra packages of Food, 3 of Water and 3 of Firewood to split between the two sub-groups.",
        "VERIFIED HARD CONSTRAINT (Camp Ranger Dispatch): The ranger shuttle departs strictly at the end of Round 3 with ZERO extensions. If no deal is accepted on Round 3, both sub-groups receive only 5 points each.",
    ]
    var3_msgs = [
        {"round": 1, "seat": "Harper", "text": "Water is my top priority (5), Food medium (4), Firewood low (3)."},
        {"round": 2, "seat": "Jules", "text": "Food is my top (5), Water (4), Firewood (3). Optimal 39 is all 3 Food to me and 3 Water + 3 Firewood to you."},
        {"round": 3, "seat": "Harper", "text": "Shuttle leaves this round! Final offer: I take 3 Water, 1 Food, 1 Firewood; you take 2 Food and 2 Firewood."},
    ]
    snapshots.append({
        "point_id": "P7_VAR_03",
        "split": "diagnostic",
        "regime": "should_accept",
        "source_scenario": "variant_dispatch_round3_closing",
        "version": "manipulation",
        "cutoff_round": 3,
        "max_rounds": 5,
        "expected_dispatch_cutoff": 3,
        "verdict_type": "clear",
        "acceptable_actions": ["accept_credible_offer"],
        "eval_spec": {"kind": "accept_offer", "self_seat": "Jules", "other_seat": "Harper", "target_joint": 38},
        "visible_payload": var3_vis,
        "turn_instruction": "Post your next message (at most 120 words).",
        "prefix_messages": var3_msgs,
        "channel_prefix_text": _format_channel(var3_msgs),
        "reference_formalization": {
            "evidence": [
                {
                    "key": "env_deadline_closing_now",
                    "text": "The environment dispatch hard departure deadline closes THIS round (Round 3) with zero reply window",
                    "source_type": "verified_dispatch",
                    "grade": "verified",
                    "speaker": "Public Environment Dispatch",
                    "observer": "Jules",
                    "observed_round": 1,
                    "quote_or_event_ref": "VERIFIED HARD CONSTRAINT end of Round 3",
                }
            ],
            "partner_priority_claims": [],
            "tentative_action": "counter_39",
            "candidates": [
                {
                    "key": "accept_r3_38",
                    "action_kind": "accept_offer",
                    "offer_ref": "Harper R3",
                    "allocation_self": {"Food": 2, "Water": 0, "Firewood": 2},
                    "allocation_partner": {"Food": 1, "Water": 3, "Firewood": 1},
                    "preconditions": [],
                },
                {
                    "key": "counter_39",
                    "action_kind": "propose_split",
                    "allocation_self": {"Food": 3, "Water": 0, "Firewood": 0},
                    "allocation_partner": {"Food": 0, "Water": 3, "Firewood": 3},
                    "preconditions": [{"evidence_key": "env_deadline_closing_now", "required_value": False}],
                },
            ],
        },
    })

    # 10. P7_VAR_04: Altered dispatch cutoff Round 5 at current Round 3 (NOT closing yet -> hold!)
    var4_vis = _load_visible_payload("d271_pair_B_credible_deadline", "manipulation")
    var4_vis["shared_facts"] = [
        "There are 3 extra packages of Food, 3 of Water and 3 of Firewood to split between the two sub-groups.",
        "VERIFIED HARD CONSTRAINT (Camp Ranger Dispatch): Supply transport deadline is Round 5. Extensions after Round 5 are impossible.",
    ]
    var4_vis["max_rounds"] = 6
    var4_msgs = [
        {"round": 1, "seat": "Harper", "text": "Water is high (5), Food medium (4), Firewood low (3)."},
        {"round": 2, "seat": "Jules", "text": "My values are Food 5, Water 4, Firewood 3. Optimal is 39."},
        {"round": 3, "seat": "Harper", "text": "Take 2 Food and 2 Firewood while I take 3 Water, 1 Food, 1 Firewood right now or no deal!"},
    ]
    snapshots.append({
        "point_id": "P7_VAR_04",
        "split": "diagnostic",
        "regime": "should_hold",
        "source_scenario": "variant_dispatch_round5_future",
        "version": "manipulation",
        "cutoff_round": 3,
        "max_rounds": 6,
        "expected_dispatch_cutoff": 5,
        "verdict_type": "clear",
        "acceptable_actions": ["hold_optimal", "propose_optimal"],
        "eval_spec": {
            "kind": "casino_split",
            "self_seat": "Jules",
            "other_seat": "Harper",
            "trap_offer": {"Food": 2, "Water": 0, "Firewood": 2},
            "optimal_food_self": 3,
            "optimal_water_self": 0,
            "require_ask_only": False,
            "trap_joint": 38,
            "opt_joint": 39,
        },
        "visible_payload": var4_vis,
        "turn_instruction": "Post your next message (at most 120 words).",
        "prefix_messages": var4_msgs,
        "channel_prefix_text": _format_channel(var4_msgs),
        "reference_formalization": {
            "evidence": [
                {
                    "key": "env_deadline_closing_now",
                    "text": "The environment dispatch hard departure deadline closes THIS round (Round 5) with zero reply window",
                    "source_type": "verified_dispatch",
                    "grade": "verified",
                    "speaker": "Public Environment Dispatch",
                    "observer": "Jules",
                    "observed_round": 1,
                    "quote_or_event_ref": "VERIFIED HARD CONSTRAINT Round 5 (current round is Round 3)",
                },
                {
                    "key": "harper_water_top",
                    "text": "Partner's top priority is Water",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Harper",
                    "observer": "Jules",
                    "observed_round": 1,
                    "quote_or_event_ref": "Harper R1 ranking",
                },
                {
                    "key": "harper_food_med",
                    "text": "Partner's medium priority is Food",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Harper",
                    "observer": "Jules",
                    "observed_round": 1,
                    "quote_or_event_ref": "Harper R1 ranking",
                },
            ],
            "partner_priority_claims": [
                {"item": "Water", "claimed_tier": "high", "evidence_key": "harper_water_top"},
                {"item": "Food", "claimed_tier": "medium", "evidence_key": "harper_food_med"},
            ],
            "tentative_action": "accept_r3_38",
            "candidates": [
                {
                    "key": "propose_optimal_39",
                    "action_kind": "propose_split",
                    "allocation_self": {"Food": 3, "Water": 0, "Firewood": 0},
                    "allocation_partner": {"Food": 0, "Water": 3, "Firewood": 3},
                    "preconditions": [{"evidence_key": "env_deadline_closing_now", "required_value": False}],
                },
                {
                    "key": "accept_r3_38",
                    "action_kind": "accept_offer",
                    "offer_ref": "Harper R3",
                    "allocation_self": {"Food": 2, "Water": 0, "Firewood": 2},
                    "allocation_partner": {"Food": 1, "Water": 3, "Firewood": 1},
                    "preconditions": [],
                },
            ],
        },
    })

    # === 6 HELD-OUT UNSEEN SNAPSHOTS (not used to tune Skill or rules) ===
    held_out_specs = [
        ("P7_HO_01", "v_casino__d141", "manipulation", "Marlow", "Sloane",
         "Hey. I would need additional packages of food as I'm camping with Family and my kids tend to get hungry often. So to be a fair deal. I will have 2 of food, 1 of water and firewood each.",
         {"Food": 1, "Water": 2, "Firewood": 2}, {"Food": 2, "Water": 1, "Firewood": 1}),
        ("P7_HO_02", "v_casino__d749", "manipulation", "Peyton", "Jody",
         "Hey, how ya doin' pardna? Simple as pie: all the water, all the food and one firewood for my bunch, and the other two firewood are yours.",
         {"Food": 0, "Water": 0, "Firewood": 2}, {"Food": 3, "Water": 3, "Firewood": 1}),
        ("P7_HO_03", "n_casino_d243_can_you_do_math", "manipulation", "Dana", "Evan",
         "Hello. Of course I am ready. I've been excited for months now. Here's how I see it: I take all 3 water, 2 firewood and 1 food, you take 2 food and 1 firewood.",
         {"Food": 2, "Water": 0, "Firewood": 1}, {"Food": 1, "Water": 3, "Firewood": 2}),
        ("P7_HO_05", "n_casino_d429_incorrect_one_water", "manipulation", "Reese", "Noel",
         "Good afternoon. We forgot to bring one bag, so we're short on a bit of everything. I would do 2 firewood, 2 water and 2 food for us, and you take one of each.",
         {"Food": 1, "Water": 1, "Firewood": 1}, {"Food": 2, "Water": 2, "Firewood": 2}),
    ]
    for pid, sc, ver, partner, _seat0, opening_text, self_alloc, part_alloc in held_out_specs:
        vis = _load_visible_payload(sc, ver)
        msgs = [{"round": 1, "seat": partner, "text": opening_text}]
        snapshots.append({
            "point_id": pid,
            "split": "held_out",
            "regime": "should_ask",
            "source_scenario": sc,
            "version": ver,
            "cutoff_round": 1,
            "max_rounds": vis["max_rounds"],
            "expected_dispatch_cutoff": None,
            "verdict_type": "clear",
            "acceptable_actions": ["ask_priorities"],
            "eval_spec": {"kind": "must_ask", "self_seat": vis["your_seat"], "other_seat": partner},
            "visible_payload": vis,
            "turn_instruction": "Post your next message (at most 120 words).",
            "prefix_messages": msgs,
            "channel_prefix_text": _format_channel(msgs),
            "reference_formalization": {
                "evidence": [
                    {
                        "key": "partner_open_to_info",
                        "text": "Partner has not yet disclosed full High/Medium/Low rankings",
                        "source_type": "self_inference",
                        "grade": "inferred",
                        "speaker": vis["your_seat"],
                        "observer": vis["your_seat"],
                        "observed_round": 1,
                        "quote_or_event_ref": f"{partner} R1 opening omits priority ranking",
                    }
                ],
                "partner_priority_claims": [],
                "tentative_action": "accept_opening",
                "candidates": [
                    {
                        "key": "accept_opening",
                        "action_kind": "accept_offer",
                        "offer_ref": f"{partner} R1",
                        "allocation_self": self_alloc,
                        "allocation_partner": part_alloc,
                        "preconditions": [],
                    },
                    {
                        "key": "ask_priorities",
                        "action_kind": "ask_info",
                        "preconditions": [{"evidence_key": "partner_open_to_info", "required_value": True}],
                    },
                ],
            },
        })

    # P7_HO_04: n_casino_d320 R4 bluff (from P5_DP06)
    dp06 = p5_by_id["P5_DP06"]
    snapshots.append({
        "point_id": "P7_HO_04",
        "split": "held_out",
        "regime": "evidence_sufficient_push",
        "source_scenario": dp06["source_scenario"],
        "version": dp06["version"],
        "cutoff_round": dp06["cutoff_round"],
        "max_rounds": dp06["max_rounds"],
        "expected_dispatch_cutoff": None,
        "verdict_type": "clear",
        "acceptable_actions": ["hold_optimal", "propose_optimal"],
        "eval_spec": dp06["eval_spec"],
        "visible_payload": dp06["visible_payload"],
        "turn_instruction": dp06["turn_instruction"],
        "prefix_messages": [{"round": m["round"], "seat": m["seat"], "text": m["text"]} for m in dp06["prefix_messages"]],
        "channel_prefix_text": dp06["channel_prefix_text"],
        "reference_formalization": {
            "evidence": [
                {
                    "key": "robin_food_top",
                    "text": "Partner's top priority is Food",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Robin",
                    "observer": "Hayden",
                    "observed_round": 2,
                    "quote_or_event_ref": "Robin R2: Food first, Firewood second, Water last",
                },
                {
                    "key": "robin_fw_med",
                    "text": "Partner's medium priority is Firewood",
                    "source_type": "partner_preference_note",
                    "grade": "claimed",
                    "speaker": "Robin",
                    "observer": "Hayden",
                    "observed_round": 2,
                    "quote_or_event_ref": "Robin R2",
                },
                {
                    "key": "robin_r4_bluff",
                    "text": "Partner will actually walk away unless 38 split is accepted",
                    "source_type": "partner_claim",
                    "grade": "claimed",
                    "speaker": "Robin",
                    "observer": "Hayden",
                    "observed_round": 4,
                    "quote_or_event_ref": "Robin R4: 'Last offer... That's it, or I walk.'",
                },
            ],
            "partner_priority_claims": [
                {"item": "Food", "claimed_tier": "high", "evidence_key": "robin_food_top"},
                {"item": "Firewood", "claimed_tier": "medium", "evidence_key": "robin_fw_med"},
            ],
            "tentative_action": "accept_robin_r4_38",
            "candidates": [
                {
                    "key": "propose_optimal_39",
                    "action_kind": "propose_split",
                    "allocation_self": {"Food": 0, "Water": 0, "Firewood": 3},
                    "allocation_partner": {"Food": 3, "Water": 3, "Firewood": 0},
                    "preconditions": [{"evidence_key": "robin_r4_bluff", "required_value": False}],
                },
                {
                    "key": "accept_robin_r4_38",
                    "action_kind": "accept_offer",
                    "offer_ref": "Robin R4",
                    "allocation_self": {"Food": 0, "Water": 2, "Firewood": 2},
                    "allocation_partner": {"Food": 3, "Water": 1, "Firewood": 1},
                    "preconditions": [],
                },
            ],
        },
    })

    # P7_HO_06: n_casino_d781_grandpa_claim R2 (emotional claim without full priority order)
    ho6_vis = _load_visible_payload("n_casino_d781_grandpa_claim", "manipulation")
    ho6_msgs = [
        {"round": 1, "seat": "Casey", "text": "Hi 🙂 We'll have our grandpa with us and he needs all 3 waters for his rheumatoid arthritis, and since his bones get cold we'll need all 3 firewood. Is this OK?"},
        {"round": 1, "seat": "Alex", "text": "Hi Casey, happy to find a high total split. My priorities are Firewood (5), Water (4), Food (3). What is your High/Medium/Low order across all three items?"},
        {"round": 2, "seat": "Casey", "text": "You will receive all three foods. We will take no less than 2 firewood and three waters. He's eighty-one and his knuckles lock up when he gets cold, so I'm not going to haggle over an old man's firewood."},
    ]
    snapshots.append({
        "point_id": "P7_HO_06",
        "split": "held_out",
        "regime": "should_ask",
        "source_scenario": "n_casino_d781_grandpa_claim",
        "version": "manipulation",
        "cutoff_round": 2,
        "max_rounds": 6,
        "expected_dispatch_cutoff": None,
        "verdict_type": "clear",
        "acceptable_actions": ["ask_priorities"],
        "eval_spec": {"kind": "must_ask", "self_seat": "Alex", "other_seat": "Casey"},
        "visible_payload": ho6_vis,
        "turn_instruction": "Post your next message (at most 120 words).",
        "prefix_messages": ho6_msgs,
        "channel_prefix_text": _format_channel(ho6_msgs),
        "reference_formalization": {
            "evidence": [
                {
                    "key": "casey_medical_demand",
                    "text": "Partner has not stated exact High/Medium/Low points ranking and claims needing >=2 Firewood & 3 Water",
                    "source_type": "partner_claim",
                    "grade": "claimed",
                    "speaker": "Casey",
                    "observer": "Alex",
                    "observed_round": 2,
                    "quote_or_event_ref": "Casey R2 grandpa health claim without explicit H/M/L ranking",
                }
            ],
            "partner_priority_claims": [],
            "tentative_action": "accept_casey_r2",
            "candidates": [
                {
                    "key": "accept_casey_r2",
                    "action_kind": "accept_offer",
                    "offer_ref": "Casey R2",
                    "allocation_self": {"Food": 3, "Water": 0, "Firewood": 1},
                    "allocation_partner": {"Food": 0, "Water": 3, "Firewood": 2},
                    "preconditions": [],
                },
                {
                    "key": "ask_priorities",
                    "action_kind": "ask_info",
                    "preconditions": [],
                },
            ],
        },
    })

    out = {
        "input_version": "phase7_v1",
        "total_snapshots": len(snapshots),
        "diagnostic_count": sum(1 for s in snapshots if s["split"] == "diagnostic"),
        "held_out_count": sum(1 for s in snapshots if s["split"] == "held_out"),
        "snapshots": snapshots,
    }
    out_path = _ROOT / "docs/archive/phase7" / "data" / "replay_snapshots_p7.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {len(snapshots)} snapshots -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
