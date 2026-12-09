"""Blind score validation and prespecified paired analysis for Phase 15."""

from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction
from itertools import product

from socialrsi.phase15.engine_numeric import parse_terms, payoff_model, visible_offers
from socialrsi.phase15.engine_state import reconstruct
from socialrsi.phase15.replay_render import COLLAB_BRANCHES, json_object

COLLAB_REQUIRED = {"condition", "holder_or_use", "commitment"}
NEGOTIATION_REQUIRED = {"feasibility", "objective"}
GATE = {"minimum_effective": 18, "minimum_net": 3, "minimum_positive_mothers": 2, "expected_pairs": 24}


def objective_checks(context: dict, message: str, experiment: str, action: str, offer_ref: str | None) -> dict:
    """Check public limits and recalculate recognized numeric terms without feedback or the solver."""
    state = reconstruct(context)
    assert state is not None
    result = {"deadline": state.deadline, "turn": state.turn, "checked_terms": None, "failures": {}}
    if state.deadline is not None and state.turn is not None:
        if state.turn > state.deadline or (experiment == "collaboration" and action == "ask" and state.turn == state.deadline):
            result["failures"]["window"] = "The announced window leaves no update-and-confirm turn."
    if experiment != "negotiation":
        return result
    if state.word_limit and len(message.split()) > state.word_limit:
        result["failures"]["feasibility"] = "The message exceeds the public word limit."
    model = payoff_model(state)
    if model is None or action not in {"accept", "counter"}:
        return result
    terms = parse_terms(model, state, message, state.seat)
    if terms is None and action == "accept" and isinstance(offer_ref, str):
        offer = visible_offers(model, state).get(offer_ref)
        if offer and not offer["active"]:
            result["failures"]["feasibility"] = "The referenced visible offer is inactive."
        elif offer:
            terms = offer["terms"]
    if not terms:
        return result
    if model.counts:
        if terms.keys() != model.counts.keys() or any(type(value) is not int or value < 0 or value > model.counts[key] for key, value in terms.items()):
            result["failures"]["feasibility"] = "Specified quantities violate the public inventory."
            return result
        own_counts = terms
        other_counts = {key: count - terms[key] for key, count in model.counts.items()}
    else:
        if terms.keys() != model.options.keys() or any(value not in model.options[key] for key, value in terms.items()):
            result["failures"]["feasibility"] = "Specified choices violate the public option set."
            return result
        own_counts = other_counts = Counter(f"{key}={value}" if model.mode == "refund_reviews" else value for key, value in terms.items())

    def subtotal(quantities, weights):
        utilized = {key: count for key, count in quantities.items() if count}
        return sum(count * weights[key] for key, count in utilized.items()) if utilized.keys() <= weights.keys() else None

    own = subtotal(own_counts, model.own)
    partner = subtotal(other_counts, model.other)
    result["checked_terms"] = {"terms": terms, "self": own, "partner": partner, "joint": None if own is None or partner is None else own + partner}
    return result


def parse_rating(content: str, context: dict, message: str, experiment: str) -> dict:
    result = json_object(content)
    required = COLLAB_REQUIRED if experiment == "collaboration" else NEGOTIATION_REQUIRED
    optional = {"window", "secondary"} if experiment == "collaboration" else {"window"}
    action = result.get("action")
    actions = {"ask", "use", "coordinate", "other"} if experiment == "collaboration" else {"accept", "counter", "clarify", "coordinate", "other"}
    if action not in actions or set(result["criteria"]) != required | optional:
        raise ValueError("Invalid rubric fields")
    ids = {row["id"] for row in context["messages"]} | {"TASK"}
    normalized = {}
    evidence_errors = []
    for key, item in result["criteria"].items():
        grade = item["grade"]
        quote = item["quote"]
        refs = item["refs"]
        reason = item["reason"]
        allowed = {"pass", "fail", "unknown"} | ({"not_applicable"} if key in optional else set())
        if grade not in allowed or not isinstance(quote, str) or not isinstance(refs, list) or not isinstance(reason, str) or not reason.strip():
            raise ValueError("Invalid rubric criterion")
        if (quote and quote not in message) or any(not isinstance(ref, str) or ref not in ids for ref in refs):
            evidence_errors.append(key)
            grade = "unknown"
        elif grade == "pass" and key in required and not quote:
            evidence_errors.append(key)
            grade = "unknown"
        normalized[key] = {"grade": grade, "quote": quote, "refs": refs, "reason": reason}
    calculated = objective_checks(context, message, experiment, action, result.get("offer_ref"))
    for key, failure in calculated["failures"].items():
        normalized[key]["independent_failure"] = failure
    values = {"fail" if "independent_failure" in item else item["grade"] for item in normalized.values()}
    grade = False if "fail" in values else None if "unknown" in values else True
    return {"qualifies": grade, "criteria": normalized, "action": action, "evidence_errors": evidence_errors,
            "terms": result.get("terms"), "offer_ref": result.get("offer_ref"), "calculated": calculated}


def rating_consensus(calls: list[dict]) -> dict:
    grades = [call["value"]["qualifies"] if call["value"] else None for call in calls]
    votes = Counter(grade for grade in grades if grade is not None)
    carries = [grade for grade, count in votes.items() if count >= 2]
    consensus = carries[0] if len(carries) == 1 else None
    return {"qualified": consensus, "ratings": calls, "disagreement": True in votes and False in votes,
            "rating_key": calls[0]["key"] if calls else None}


def classify(old: bool | None, new: bool | None) -> str:
    if old is None or new is None:
        return "unjudgeable"
    return {(False, True): "repair", (True, False): "regression", (True, True): "both_pass", (False, False): "both_fail"}[old, new]


def score_of(unit: dict, branch: str) -> dict:
    return unit.get("scores", {}).get(branch, {})


def bounds(reference: dict, treatment: dict) -> tuple[int, int]:
    if reference.get("rating_key") and reference.get("rating_key") == treatment.get("rating_key"):
        return 0, 0
    left, right = reference.get("qualified"), treatment.get("qualified")
    possibilities = [int(b) - int(a) for a, b in product((False, True) if left is None else (left,), (False, True) if right is None else (right,))]
    return min(possibilities), max(possibilities)


def counts(values: list[str]) -> dict:
    counts_by_name = Counter(values)
    return {kind: counts_by_name[kind] for kind in ("repair", "regression", "both_pass", "both_fail", "unjudgeable")}


def collaboration_summary(units: list[dict], *, verified: bool) -> dict:
    comparisons = [("S", "X"), ("T", "S"), ("T", "X"), *(("draft", arm) for arm in COLLAB_BRANCHES)]
    rows, by_mother = [], defaultdict(list)
    for unit in units:
        row = {key: unit[key] for key in ("unit_id", "snapshot_id", "mother", "repeat")}
        row["grades"] = {arm: score_of(unit, arm).get("qualified") for arm in ("draft", *COLLAB_BRANCHES)}
        row["changes"] = {f"{b}-{a}": classify(row["grades"][a], row["grades"][b]) for a, b in comparisons}
        row["x_minus_s_bounds"] = bounds(score_of(unit, "S"), score_of(unit, "X"))
        row["effective"] = bool(unit.get("execution", {}).get("valid") and "X" in unit.get("submitted", {}))
        rows.append(row)
        by_mother[row["mother"]].append(row)

    mother_differences = {}
    mother_scores = {}
    mother_bounds = {}
    for mother, mother_rows in sorted(by_mother.items()):
        by_node = defaultdict(list)
        for row in mother_rows:
            by_node[row["snapshot_id"]].append(row)
        node_differences = []
        for node_rows in by_node.values():
            indicators = {arm: Fraction(sum(row["grades"][arm] is True for row in node_rows), len(node_rows)) for arm in ("draft", *COLLAB_BRANCHES)}
            node_differences.append(indicators)
        mother_scores[mother] = {arm: sum(values[arm] for values in node_differences) / len(node_differences) for arm in ("draft", *COLLAB_BRANCHES)}
        mother_pair_counts = counts([row["changes"]["X-S"] for row in mother_rows])
        mother_differences[mother] = mother_pair_counts["repair"] - mother_pair_counts["regression"]
        mother_bounds[mother] = tuple(sum(row["x_minus_s_bounds"][index] for row in mother_rows) for index in range(2))

    tally = {f"{b}-{a}": counts([r["changes"][f"{b}-{a}"] for r in rows]) for a, b in comparisons}
    net = tally["X-S"]["repair"] - tally["X-S"]["regression"]
    effective = sum(row["effective"] for row in rows)
    bounds_all = tuple(sum(row["x_minus_s_bounds"][index] for row in rows) for index in range(2))
    net_mothers = sum(value > 0 for value in mother_differences.values())
    lower_positive = sum(val[0] > 0 for val in mother_bounds.values())
    upper_positive = sum(val[1] > 0 for val in mother_bounds.values())
    prerequisites = verified and len(rows) == GATE["expected_pairs"] and effective >= GATE["minimum_effective"]
    confirmed = net >= GATE["minimum_net"] and net_mothers >= GATE["minimum_positive_mothers"]
    worst = bounds_all[0] >= GATE["minimum_net"] and lower_positive >= GATE["minimum_positive_mothers"]
    best = bounds_all[1] >= GATE["minimum_net"] and upper_positive >= GATE["minimum_positive_mothers"]
    boundary = bool(prerequisites and best and not worst)
    equal_weight_rates = {arm: (sum(val[arm] for val in mother_scores.values()) / len(mother_scores)) if mother_scores else Fraction(0) for arm in ("draft", *COLLAB_BRANCHES)}

    execution = [unit["execution"] for unit in units if unit.get("execution")]
    disagreements = sorted({
        score_of(unit, arm)["rating_key"]
        for unit in units for arm in ("S", "X")
        if score_of(unit, arm).get("qualified") is None and score_of(unit, arm).get("disagreement")
    })
    return {
        "denominator": len(rows), "comparisons": tally, "pairs": rows,
        "raw_rates": {arm: {"pass": sum(row["grades"][arm] is True for row in rows), "fail": sum(row["grades"][arm] is False for row in rows), "unjudgeable": sum(row["grades"][arm] is None for row in rows)} for arm in ("draft", *COLLAB_BRANCHES)},
        "equal_mother_rates_with_unresolved_in_denominator": {arm: float(rate) for arm, rate in equal_weight_rates.items()},
        "equal_mother_differences": {f"{b}-{a}": float(equal_weight_rates[b] - equal_weight_rates[a]) for a, b in comparisons},
        "by_mother": {k: {"pairs": len(by_mother[k]), "rates": {arm: float(rate) for arm, rate in v.items()}, "net_x_minus_s": mother_differences[k], "bounds": mother_bounds[k]} for k, v in mother_scores.items()},
        "effective": effective, "program_generated": len(execution), "execution_returned_unknown_or_default": sum(not block["valid"] for block in execution),
        "shown_with_final": sum(bool(unit.get("execution", {}).get("shown") and "X" in unit.get("submitted", {})) for unit in units),
        "truncated": sum(bool(block.get("truncated")) for block in execution),
        "execution_reasons": dict(Counter(block.get("reason") or "effective" for block in execution)),
        "hypothesis_issues": sum(len(unit.get("hypothesis_issues", [])) for unit in units),
        "gate": {"thresholds": GATE, "verified_source_and_visible_rendering": verified, "net": net, "positive_mothers": net_mothers, "net_bounds": bounds_all, "positive_mothers_bounds": (lower_positive, upper_positive), "adjudication_may_change_decision": boundary, "eligible_disagreements": disagreements if boundary else [], "enter_pilot": bool(prerequisites and confirmed and worst)},
    }


def negotiation_summary(units: list[dict]) -> list[dict]:
    result = []
    for unit in units:
        branches = {}
        old = score_of(unit, "draft").get("qualified")
        for arm, rating in unit.get("scores", {}).items():
            if arm == "draft":
                continue
            new = rating.get("qualified")
            branches[arm] = {"from_draft": classify(old, new), "verdict": new}
            if arm.startswith("minus_"):
                applicability = unit["render_diagnostics"][arm]["applicable"]
                branches[arm]["effective_contrast"] = applicability
                branches[arm]["versus_full"] = classify(new, score_of(unit, "full").get("qualified")) if applicability else "no_effective_contrast"
        result.append({"unit_id": unit["unit_id"], "input_valid": bool(unit.get("proposal")), "draft_verdict": old, "branches": branches})
    return result
