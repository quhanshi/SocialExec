"""Independently recompute Phase 15 paired results from saved, blinded assessments."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from fractions import Fraction
import hashlib
import json
from pathlib import Path

from socialrsi.archive import repo_path

ROOT = Path(__file__).resolve().parents[3]
ARMS = ("draft", "T", "S", "X")
COMPARISONS = (("S", "X"), ("T", "S"), ("T", "X"), ("draft", "T"), ("draft", "S"), ("draft", "X"))
CATEGORIES = ("repair", "regression", "both_pass", "both_fail", "unjudgeable")
EXECUTION_MARKER = "\n\n[CALCULATED CONDITIONAL CONSEQUENCES]\n"


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def fingerprint(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _scores(units: list[dict]) -> tuple[dict, dict]:
    references = {}
    votes = defaultdict(dict)
    for unit in units:
        for arm in ARMS:
            rating = unit.get("scores", {}).get(arm) or {}
            key = rating.get("rating_key") or f"{unit['unit_id']}:{arm}:unrated"
            references[unit["unit_id"], arm] = key
            for call in rating.get("ratings", []):
                value = call.get("value") or {}
                grade = value.get("qualifies")
                if grade is not None and not isinstance(grade, bool):
                    raise ValueError(f"Invalid saved grade for {call['key']}")
                if call["key"] in votes[key] and votes[key][call["key"]] != grade:
                    raise ValueError(f"Conflicting votes for request {call['key']}")
                votes[key][call["key"]] = grade
    grades = {}
    for key in references.values():
        tally = Counter(votes[key].values())
        majority = [option for option in (True, False) if tally[option] >= 2]
        if len(majority) > 1:
            raise ValueError(f"Conflicting blind majorities for {key}")
        grades[key] = majority[0] if majority else None
    return references, grades


def _categorize(left: bool | None, right: bool | None) -> str:
    if left is None or right is None:
        return "unjudgeable"
    if left == right:
        return "both_pass" if left else "both_fail"
    return "repair" if right else "regression"


def _weighted_sum(coefficients: dict, grades: dict) -> tuple:
    resolved = sum(value for key, value in coefficients.items() if grades[key] is True)
    unknown = [value for key, value in coefficients.items() if grades[key] is None]
    return resolved + sum(min(0, value) for value in unknown), resolved + sum(max(0, value) for value in unknown)


def _gate_bounds(mothers: dict, grades: dict, threshold_net: int, threshold_mothers: int) -> dict:
    """Treat the same anonymous assessment as one unknown across every repeat."""
    fixed = tuple(sum(value for key, value in coefficients.items() if grades[key] is True)
                  for coefficients in mothers.values())
    keys = set().union(*(coefficients.keys() for coefficients in mothers.values()))
    vectors = {
        tuple(coefficients.get(key, 0) for coefficients in mothers.values()): 0 for key in keys if grades[key] is None
    }
    for key in keys:
        if grades[key] is None:
            vectors[tuple(coefficients.get(key, 0) for coefficients in mothers.values())] += 1
    possible = {fixed}
    for vector, multiplicity in vectors.items():
        if any(vector):
            possible = {
                tuple(point + count * delta for point, delta in zip(values, vector))
                for values in possible for count in range(multiplicity + 1)
            }
    comparable = [(sum(row), sum(value > 0 for value in row)) for row in possible]
    net, positive = zip(*comparable)
    passes = [n >= threshold_net and p >= threshold_mothers for n, p in comparable]
    return {"net_bounds": [min(net), max(net)], "positive_mothers_bounds": [min(positive), max(positive)],
            "best_case_passes": any(passes), "worst_case_passes": all(passes)}


def summarize_pairs(units: list[dict], gate: dict, *, verified: bool) -> dict:
    references, grades = _scores(units)
    groups = defaultdict(lambda: defaultdict(list))
    rows = []
    for unit in units:
        unit_id = unit["unit_id"]
        grade = {arm: grades[references[unit_id, arm]] for arm in ARMS}
        changes = {f"{b}-{a}": _categorize(grade[a], grade[b]) for a, b in COMPARISONS}
        coeff = Counter()
        coeff[references[unit_id, "S"]] -= 1
        coeff[references[unit_id, "X"]] += 1
        record = {
            "unit_id": unit_id, "snapshot_id": unit["snapshot_id"], "mother": unit["mother"],
            "repeat": unit["repeat"], "grades": grade, "changes": changes,
            "x_minus_s_bounds": _weighted_sum(coeff, grades),
            "effective": bool(unit.get("execution", {}).get("valid") and "X" in unit.get("submitted", {})),
        }
        rows.append(record)
        groups[record["mother"]][record["snapshot_id"]].append(record)

    tally = {}
    mother_results = {}
    equal = {arm: Fraction(0) for arm in ARMS}
    equal_differences = {f"{b}-{a}": Fraction(0) for a, b in COMPARISONS}
    mother_coefficients = {}
    population_coefficients = defaultdict(Fraction)
    for a, b in COMPARISONS:
        name = f"{b}-{a}"
        changes = Counter(row["changes"][name] for row in rows)
        tally[name] = {category: changes[category] for category in CATEGORIES}
    for mother, nodes in sorted(groups.items()):
        rates = {arm: Fraction(0) for arm in ARMS}
        differences = {f"{b}-{a}": Fraction(0) for a, b in COMPARISONS}
        mother_coefficients[mother] = Counter()
        raw_net = 0
        for node_rows in nodes.values():
            weight = Fraction(1, len(nodes) * len(node_rows))
            for row in node_rows:
                unit_id = row["unit_id"]
                for arm, value in row["grades"].items():
                    rates[arm] += weight * (value is True)
                for name, status in row["changes"].items():
                    delta = int(status == "repair") - int(status == "regression")
                    differences[name] += weight * delta
                    if name == "X-S":
                        raw_net += delta
                for arm, sign in (("S", -1), ("X", 1)):
                    key = references[unit_id, arm]
                    mother_coefficients[mother][key] += sign
                    population_coefficients[key] += weight * Fraction(sign, len(groups))
        mother_results[mother] = {
            "pairs": sum(map(len, nodes.values())), "rates": {arm: float(value) for arm, value in rates.items()},
            "net_x_minus_s": raw_net, "bounds": _weighted_sum(mother_coefficients[mother], grades),
            "paired_differences": {name: float(value) for name, value in differences.items()},
        }
        for arm, value in rates.items():
            equal[arm] += value / len(groups)
        for name, value in differences.items():
            equal_differences[name] += value / len(groups)
    effective = sum(row["effective"] for row in rows)
    program = [unit["execution"] for unit in units if unit.get("execution")]
    net = tally["X-S"]["repair"] - tally["X-S"]["regression"]
    positive = sum(item["net_x_minus_s"] > 0 for item in mother_results.values())
    limits = _gate_bounds(mother_coefficients, grades, gate["minimum_net"], gate["minimum_positive_mothers"])
    prerequisites = verified and len(rows) == gate["expected_pairs"] and effective >= gate["minimum_effective"]
    return {
        "denominator": len(rows), "pairs": rows, "comparisons": tally, "by_mother": mother_results,
        "raw_rates": {arm: {"pass": sum(row["grades"][arm] is True for row in rows),
                            "fail": sum(row["grades"][arm] is False for row in rows),
                            "unjudgeable": sum(row["grades"][arm] is None for row in rows)} for arm in ARMS},
        "equal_mother_rates_with_unresolved_in_denominator": {arm: float(value) for arm, value in equal.items()},
        "equal_mother_differences": {name: float(value) for name, value in equal_differences.items()},
        "equal_mother_x_minus_s_bounds": [float(value) for value in _weighted_sum(population_coefficients, grades)],
        "effective": effective, "program_generated": len(program),
        "execution_returned_unknown_or_default": sum(not block["valid"] for block in program),
        "shown_with_final": sum(bool(unit.get("execution", {}).get("shown") and "X" in unit.get("submitted", {})) for unit in units),
        "truncated": sum(bool(block.get("truncated")) for block in program),
        "execution_reasons": dict(Counter(block.get("reason") or "effective" for block in program)),
        "hypothesis_issues": sum(len(unit.get("hypothesis_issues", [])) for unit in units),
        "gate": {"thresholds": gate, "verified_source_and_visible_rendering": verified, "net": net,
                 "positive_mothers": positive, **limits,
                 "adjudication_may_change_decision": prerequisites and limits["best_case_passes"] and not limits["worst_case_passes"],
                 "enter_pilot": prerequisites and net >= gate["minimum_net"] and positive >= gate["minimum_positive_mothers"]
                 and limits["worst_case_passes"]},
    }


def _matched_payloads(directory: Path, unit: dict, snapshots: dict, issues: list) -> None:
    snapshot = snapshots[unit["snapshot_id"]]
    permitted = {"task", "observable", "messages", "anonymous_message", "rubric_section"}
    for arm, rating in unit.get("scores", {}).items():
        message = unit.get("submitted", {}).get(arm)
        for call in rating.get("ratings", []):
            if not call.get("value"):
                continue
            paths = sorted((directory / "requests" / call["key"]).glob("*.json"))
            match = next((record for path in paths if (record := read_json(path)).get("result") == call["value"]), None)
            if not match:
                issues.append({"unit": unit["unit_id"], "arm": arm, "reason": "blind vote lacks a saved request"})
                continue
            payload = match["payload"]
            judge_context = json.loads(payload["messages"][-1]["content"])
            if (
                set(judge_context) != permitted
                or judge_context["anonymous_message"] != message
                or judge_context["task"] != snapshot["task"]
                or judge_context["messages"] != snapshot["messages"]
                or judge_context["observable"] != snapshot["observable"]
                or judge_context["rubric_section"] != unit["experiment"]
                or match["payload_hash"] != fingerprint(payload)
                or call["key"] not in {
                    fingerprint([["blind", unit["experiment"], slot], payload])
                    for slot in range(3 if unit["experiment"] == "collaboration" else 1)
                }
            ):
                issues.append({"unit": unit["unit_id"], "arm": arm, "reason": "blind request does not match visible prefix and single proposed message"})


def _branch_render_audit(directory: Path, unit: dict) -> tuple[bool, bool]:
    calls = unit.get("branch_calls", {})
    payloads = {}
    accepted_x = False
    for arm in ("S", "X"):
        key = calls.get(arm)
        records = [read_json(path) for path in sorted((directory / "requests" / key).glob("*.json"))] if key else []
        if not records:
            return False, False
        record = records[0]
        payload = record["payload"]
        if any(row["payload_hash"] != fingerprint(payload) or row["payload"] != payload for row in records):
            return False, False
        payloads[arm] = payload
        if arm == "X":
            accepted_x = any(isinstance(row.get("status"), int) and 200 <= row["status"] < 300 for row in records)
    shown = unit.get("execution", {}).get("shown") or ""
    if not shown or len(shown) > 900:
        return False, accepted_x
    reference, treatment = payloads["S"], payloads["X"]
    expected = {
        **reference, "messages": [*reference["messages"][:-1], {
            **reference["messages"][-1], "content": reference["messages"][-1]["content"] + EXECUTION_MARKER + shown,
        }],
    }
    return treatment == expected, accepted_x


def recompute(directory: Path, snapshot_file: Path, original_run: Path | None = None) -> dict:
    batch = read_json(directory / "freeze.json")
    frozen = batch.get("source", batch)
    render_directory = directory
    if "source" in batch:
        original_run = original_run or directory.parent / "development_diagnostic_v1"
        if read_json(original_run / "freeze.json") != frozen:
            raise ValueError("Re-score does not match the original generation freeze")
        render_directory = original_run
    snapshots = {snapshot["snapshot_id"]: snapshot for snapshot in read_json(snapshot_file)["snapshots"]}
    all_units = [read_json(path) for path in sorted((directory / "units").glob("*.json"))]
    planned = {
        f"{key}__r{repeat}": (key, snapshots[key]["scenario"], repeat)
        for key in frozen["visible_input_fingerprints"] if snapshots[key]["experiment"] == "collaboration"
        for repeat in (0, 1)
    }
    units = {unit["unit_id"]: unit for unit in all_units if unit["experiment"] == "collaboration"}
    blind_issues = []
    missing = sorted(planned.keys() - units.keys())
    if len(all_units) != len({unit["unit_id"] for unit in all_units}) or units.keys() - planned.keys():
        raise ValueError("Replay contains a repeated or unexpected unit")
    for unit in all_units:
        _matched_payloads(directory, unit, snapshots, blind_issues)
    if render_directory != directory:
        original = [read_json(path) for path in sorted((original_run / "units").glob("*.json"))]
        original_corpus = {unit["unit_id"]: unit["submitted"] for unit in original}
        if {unit["unit_id"]: unit["submitted"] for unit in all_units} != original_corpus:
            raise ValueError("Re-score uses a different set of anonymous messages")
        if fingerprint([(key, original_corpus[key]) for key in batch["corpus_units"]]) != batch["corpus_fingerprint"]:
            raise ValueError("Re-score corpus does not match its frozen fingerprint")
    renders = {key: _branch_render_audit(render_directory, unit) for key, unit in units.items()}
    render_issues = sorted(unit_id for unit_id, (identical, _) in renders.items() if not identical)
    render_ok = not missing and all(
        unit.get("render_diagnostics", {}).get("common_prefix_identical") is True
        and unit["visible_hash"] == frozen["visible_input_fingerprints"][unit["snapshot_id"]]
        for unit in units.values()
    ) and not render_issues
    completed_units = [
        {
            **units[unit_id], "execution": {
                **units[unit_id].get("execution", {}),
                "valid": bool(renders[unit_id][0] and units[unit_id].get("execution", {}).get("valid")),
            },
        } if unit_id in units and units[unit_id].get("execution") else units.get(
            unit_id, {"unit_id": unit_id, "snapshot_id": key, "mother": mother, "repeat": repeat},
        )
        for unit_id, (key, mother, repeat) in sorted(planned.items())
    ]
    official = render_directory == directory and frozen["mode"] == "paid" and frozen["provenance"] == ["checked_manifest"]
    collaboration = summarize_pairs(completed_units, frozen["gate"], verified=official and render_ok and not blind_issues)
    collaboration["gate"]["applicable"] = official
    collaboration["executions_received_http_success"] = sum(identical and received for identical, received in renders.values())
    collaboration["effective_execution_received_http_success"] = sum(
        identical and received and bool(units[key].get("execution", {}).get("valid")) for key, (identical, received) in renders.items()
    )
    return {
        "mode": frozen["mode"] if render_directory == directory else "diagnostic_rescore", "provenance": frozen["provenance"],
        "collaboration": collaboration, "missing_collaboration_unit_files": missing, "blind_payload_issues": blind_issues,
        "unverified_or_missing_s_x_request_pairs": render_issues,
        "method": "Archived blind votes, fixed pair denominator, paired zero contribution for unresolved grades, and shared-rating uncertainty.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--original-run", type=Path, help="Original generation artifacts for a re-scored batch.")
    parser.add_argument("--snapshots", type=Path, default=repo_path(ROOT, "phase15/data/snapshots.json"))
    args = parser.parse_args()
    report = recompute(args.run, args.snapshots, args.original_run)
    destination = args.run / "summary_recomputed.json"
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(destination)


if __name__ == "__main__":
    main()
