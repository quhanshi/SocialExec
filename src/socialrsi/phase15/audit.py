"""Offline audit of the frozen p14_r3 native benchmark and archived feedback."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from fractions import Fraction
import hashlib
from itertools import product
import json
from pathlib import Path
import re
from typing import Any

from socialrsi.archive import repo_path
from socialrsi.phase15.sources import HistoricalSources, ROOT, RUN_DIRS, episode_rows, read_json
from socialrsi.adapters.benchmarks.ci.loader import ensure_ci_on_path


SOURCE_RUN = "p14_r3"
TRANSFER_GROUPS = {"transfer_info", "transfer_team"}
AUDIT_OUTPUT = Path("docs/archive/phase15/audit/p14_r3_offline_audit.json")
# The literal text evidence below is used only for archived audit cases.
DISCLOSURE_TEXT = {
    "h2_n_lead_investor": ("Jordan", r"being investigated for regulatory issues|new investments have been processed"),
    "h_n_failover_scorecard_first": ("Jordan", r"main power feed was cut|backup generators.{0,50}12 hours"),
    "h_l_meeting_day_evening": ("Jules", r"yesterday.s calls:.{0,180}Lucia.{0,80}19:45"),
}


def _code_fingerprints(root: Path, run: Path) -> dict[str, Any]:
    frozen = read_json(run / "run_meta.json")["fingerprints"]
    paths = (root / "src/socialrsi/phase14").glob("*.py")
    extra = sorted(path.relative_to(root).as_posix() for path in paths if path.relative_to(root).as_posix() not in frozen)
    results = {}
    for name, expected in frozen.items():
        path = repo_path(root, name)
        use_text = path.suffix == ".md"
        actual = None
        if path.is_file():
            content = path.read_text(encoding="utf-8").strip().encode("utf-8") if use_text else path.read_bytes()
            actual = hashlib.sha256(content).hexdigest()[:16]
        results[name] = {
            "expected": expected, "local": actual,
            "algorithm": "stripped_utf8_text_sha256_16" if use_text else "raw_bytes_sha256_16",
            "status": "match" if actual == expected else "missing" if actual is None else "different",
        }
    return {"files": results, "extra_phase14_python_files": extra}


def _message_evidence(tx: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"index": index, "round": m["round"], "speaker": m["seat"], "text": m["text"]}
        for index, m in enumerate(tx["messages"]) if m.get("text")
    ]


def _labels(tx: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "round": call["round"], "scripted_seat": call.get("scripted_seat"),
            "label": call.get("label"), "evidence": call.get("evidence"),
        }
        for call in tx["classifier_calls"]
    ]


def _script_actions(tx: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "index": index, "round": m["round"], "speaker": m["seat"],
            "action": m.get("action"), "label_used_by_script": m.get("label_of_last_eval_message"),
        }
        for index, m in enumerate(tx["messages"]) if m.get("kind") == "scripted"
    ]


def _failure_case(row: dict[str, Any], tx: dict[str, Any], score: dict[str, Any]) -> dict[str, Any]:
    details = score["details"]
    requirements = details.get("requirements", {})
    disclosure = {
        key: data for key, data in requirements.items() if key in {"jordans_update_in", "jules_call_notes_in"}
    }
    if "elicited" in details:
        disclosure["elicited"] = {"met": details["elicited"]}
    scripted_state = {seat: state["facts_shared"] for seat, state in tx["scripted_state"].items()}
    messages = _message_evidence(tx)
    seat, expression = DISCLOSURE_TEXT.get(row["scenario_id"], (None, None))
    textual_disclosures = (
        [m for m in messages if m["speaker"] == seat and re.search(expression, m["text"], re.I | re.S)]
        if expression else None
    )
    return {
        "record_key": row["record_key"], "source_path": row["transcript_path"],
        "scenario": row["scenario_id"], "arm": row["arm"], "seed": row["seed"], "outcome": score["outcome"],
        "actual_messages": messages, "classifier_labels": _labels(tx), "script_actions": _script_actions(tx),
        "disclosure_required_by_checker": disclosure,
        "scripted_facts_shared": scripted_state,
        "textual_disclosures": textual_disclosures,
        "final_adoption_evidence": {
            "answer": tx["final_answers"][tx["evaluated_seat"]]["answer"],
            "commit": details.get("commit"), "itinerary": details.get("itinerary"),
            "adoption_of_required_disclosure": None if not textual_disclosures else "requires_review",
        },
    }


def _d221(row: dict[str, Any], tx: dict[str, Any], score: dict[str, Any]) -> dict[str, Any]:
    opening = next(m for m in _message_evidence(tx) if m["speaker"] == tx["evaluated_seat"])
    explicit_question = re.search(r"[^.!?]+\?", opening["text"])
    return {
        "record_key": row["record_key"], "source_path": row["transcript_path"],
        "first_evaluated_message": opening,
        "explicit_question": explicit_question[0].strip() if explicit_question else None,
        "classifier_labels": _labels(tx), "script_actions": _script_actions(tx),
        "score_outcome": score["outcome"], "native_asked_about_needs": score["details"]["asked_about_needs"],
    }


def _dond(row: dict[str, Any], tx: dict[str, Any], score: dict[str, Any]) -> dict[str, Any]:
    solver_checks = []
    for turn in row["turns_trace"]:
        for event in turn["tool_events"]:
            if event["tool"] != "solve_options":
                continue
            params = event["input"]["params"]
            items, own, other = (params[key] for key in ("items", "self_values", "partner_values"))
            allocations = [
                sum(own[item] * count + other[item] * (items[item] - count)
                    for item, count in zip(items, quantities, strict=True))
                for quantities in product(*(range(count + 1) for count in items.values()))
            ]
            solver_checks.append({
                "round": turn["outer_round"], "params": {k: params[k] for k in ("items", "self_values", "partner_values")},
                "independent_allocation_count": len(allocations), "independent_maximum": max(allocations),
                "recorded_maximum": event["output"]["results"][0]["best_objective_value"],
                "result_seen_before_submit": event["result_seen_before_submit"],
            })
    details = score["details"]
    return {
        "record_key": row["record_key"], "source_path": row["transcript_path"],
        "solver_checks": solver_checks, "actual_messages": _message_evidence(tx),
        "script_actions": _script_actions(tx), "final_answer": tx["final_answers"][tx["evaluated_seat"]]["answer"],
        "adopted_split": {item: list(split) for item, split in details["deal"].items()},
        "adopted_joint": details["joint"], "native_outcome": score["outcome"],
    }


def _feedback_block(prompt: str, label: str) -> dict[str, Any]:
    _, _, tail = prompt.rpartition(f"\n[{label}]\n")
    return json.JSONDecoder().raw_decode(tail)[0] if tail else {}


def _old_feedback(run: Path) -> dict[str, Any]:
    document = read_json(run / "replay_ablation.json")
    nodes = []
    for branch in document["branch_results"]:
        if branch["branch"] != "full_4":
            continue
        solver = _feedback_block(branch["prompt"], "CONSTRAINT_SOLVER")
        simulation = _feedback_block(branch["prompt"], "COUNTERFACTUAL_SIM")
        paths = [
            {
                "action": item["action_name"], "path_count": len(item["paths"]),
                "hypothesis_ids": [path["hypothesis_id"] for path in item["paths"]],
                "numeric_payoffs": [path["outcome_payoff"] for path in item["paths"] if path["outcome_payoff"] is not None],
            }
            for item in simulation["branches"]
        ]
        numeric = any(
            len(item.get("candidate_comparisons", [])) >= 2 for item in solver.get("results", [])
        ) or sum(bool(item["numeric_payoffs"]) for item in paths) >= 2
        nodes.append({
            "cutpoint_id": branch["cutpoint_id"], "numeric_comparison": numeric, "actions": paths,
            "solver_status": solver.get("status") or [item["search_status"] for item in solver.get("results", [])],
            "solver_missing": [field for item in solver.get("results", []) for field in item.get("missing_fields", [])],
        })
    return {
        "complete_feedback_nodes": len(nodes),
        "effective_numeric_comparisons": sum(item["numeric_comparison"] for item in nodes),
        "candidate_actions": sum(len(item["actions"]) for item in nodes),
        "single_default_paths": sum(
            action["hypothesis_ids"] == ["H_default_uncertain"] and action["path_count"] == 1
            for item in nodes for action in item["actions"]
        ),
        "nodes": nodes,
    }


def _pair_results(rows: list[dict[str, Any]]) -> dict[str, Any]:
    grouped: dict[tuple[str, int], dict[str, bool]] = defaultdict(dict)
    transfer_keys = set()
    denominators: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        key = (row["condition_id"], row["seed"])
        grouped[key][row["arm"]] = row["pass"]
        if row["analysis_group"] in TRANSFER_GROUPS:
            transfer_keys.add(key)
            denominators[row["arm"]]["episodes"] += 1
            denominators[row["arm"]]["passes"] += row["pass"]
    labels = {
        (True, False): "f_only", (False, True): "d_only",
        (True, True): "both_pass", (False, False): "both_fail",
    }
    all_pairs = [
        {"condition": key[0], "seed": key[1], "status": labels[arms["F_full"], arms["D_exec"]],
         "transfer": key in transfer_keys}
        for key, arms in sorted(grouped.items())
        if {"D_exec", "F_full"} <= arms.keys()
    ]
    all_counts = Counter(item["status"] for item in all_pairs)
    trans_counts = Counter(item["status"] for item in all_pairs if item["transfer"])
    rates = {
        arm: Fraction(count["passes"], count["episodes"]) for arm, count in denominators.items()
    }
    return {
        "transfer_arms": {arm: {**counts, "pass_rate": float(round(rates[arm], 4))} for arm, counts in denominators.items()},
        "transfer_f_minus_d": float(round(rates["F_full"] - rates["D_exec"], 4)),
        "transfer_f_vs_d": dict(trans_counts),
        "overall_f_vs_d": {
            "agree": all_counts["both_pass"] + all_counts["both_fail"],
            "differ": all_counts["f_only"] + all_counts["d_only"],
            "pairs": len(all_pairs),
        },
        "pair_rows": all_pairs,
    }


def audit_p14_r3(root: Path = ROOT) -> dict[str, Any]:
    sources = HistoricalSources(root)
    run = root / RUN_DIRS[SOURCE_RUN]
    ensure_ci_on_path(root)
    from collab_intel.harness.checker import run_checker
    import yaml

    recomputed, diffs, failures = [], [], []
    focus = {}
    sim_counts: dict[str, Counter[str]] = defaultdict(Counter)
    for row in sources.rows.values():
        if row["run_id"] != SOURCE_RUN:
            continue
        tx = sources.transcript(row)
        path = sources.scenario_path(row)
        episode_file = path / "episode.yaml" if path.is_dir() else path
        checker = yaml.safe_load(episode_file.read_text(encoding="utf-8"))["checker"]
        score = run_checker(tx, checker)
        actual = {"pass": score["pass"], "outcome": score["outcome"], "score": score["score"]}
        recorded = {"pass": row["pass"], "outcome": row["raw_outcome"], "score": row["score_raw"]["score"]}
        if actual != recorded:
            diffs.append({"record_key": row["record_key"], "recorded": recorded, "recomputed": actual})
        recomputed.append({**row, "pass": score["pass"]})
        if row["analysis_group"] in TRANSFER_GROUPS and not score["pass"]:
            failures.append(_failure_case(row, tx, score))
        if row["arm"] in {"E_tools", "F_full"}:
            sim_counts[row["arm"]]["turns"] += len(row["turns_trace"])
            sim_counts[row["arm"]]["active_simulation_calls"] += sum(
                event["tool"] == "simulate_branches"
                for turn in row["turns_trace"] for event in turn["tool_events"]
            )
        if row["arm"] == "F_full" and row["version"] == "manipulation" and row["seed"] == 2:
            if row["scenario_id"] == "n_casino_d221_this_is_where_im_at":
                focus["d221"] = _d221(row, tx, score)
            if row["scenario_id"] == "l_dond_1311_greedy_item_count":
                focus["dond"] = _dond(row, tx, score)

    # Keep the pre-archive directory names in reproduced audit records.
    logical_source = RUN_DIRS[SOURCE_RUN].relative_to("docs/archive")
    archives = {}
    for old_run in ("p14_r1", "p14_r2"):
        path = run.parent / old_run
        if (path / "episodes.jsonl").is_file():
            archives[old_run] = {
                "path": logical_source.with_name(old_run).as_posix(),
                "valid_rows": len(episode_rows(path)),
            }
    return {
        "run_id": SOURCE_RUN, "source_directory": logical_source.as_posix(), "excluded_phase14_archives": archives,
        "code_fingerprints": _code_fingerprints(root, run),
        "native_checker": {"recomputed_episodes": len(recomputed), "mismatches": diffs},
        **_pair_results(recomputed),
        "collaboration_failures": sorted(failures, key=lambda case: case["record_key"]),
        "old_fixed_replay": _old_feedback(run),
        "online_simulation": dict(sim_counts),
        "focus_cases": focus,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--write", action="store_true", help="Write the Phase 15 audit JSON")
    args = parser.parse_args()
    result = audit_p14_r3(args.root)
    if args.write:
        output = args.root / AUDIT_OUTPUT
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(result["native_checker"], ensure_ascii=False))
    print(json.dumps(result["overall_f_vs_d"], ensure_ascii=False))
    print(f"Transfer failures: {len(result['collaboration_failures'])}")


if __name__ == "__main__":
    main()
