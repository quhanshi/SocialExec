from copy import deepcopy
from itertools import product

import pytest

from socialrsi.phase15.engine import evaluate
from socialrsi.phase15.engine_numeric import PayoffModel, score_terms, solve
from socialrsi.phase15.engine_preview import fixture_for
from socialrsi.phase15.sources import load_snapshots


@pytest.fixture(scope="module")
def snapshots(historical_sources):
    return {item["snapshot_id"]: item for item in load_snapshots()}


def _feedback(snapshots, key):
    snapshot = snapshots[key]
    return evaluate(snapshot, fixture_for(snapshot))


def test_casino_inventory_and_tied_optima_by_independent_enumeration(snapshots):
    feedback = _feedback(snapshots, "rp_d221_ctrl_b_r2")
    solver = feedback["solver"]
    brute = [(5*f + 3*(3-f) + 3*w + 5*(3-w) + 4*b + 4*(3-b), (f, w, b))
             for f, w, b in product(range(4), repeat=3)]
    best = max(points for points, _ in brute)
    ties = {terms for points, terms in brute if points == best}
    assert solver["counts"] == {"food": 3, "water": 3, "firewood": 3}
    assert solver["checked"] == solver["feasible_count"] == len(brute) == 64
    assert best == solver["best"] == 42
    assert {(x["food"], x["water"], x["firewood"]) for x in solver["tied_optima"]} == ties
    assert any(row["terminal"] == "confirmed" and row["outcome_score"] == 42
               and row["updates"][-1]["turn"] < feedback["state"]["deadline"]
               for row in feedback["sim"]["branches"])


@pytest.mark.parametrize("key", ["rp_dond_d_r4", "rp_dond_f_r4"])
def test_dond_hold_and_accept_have_different_conditions(snapshots, key):
    feedback = _feedback(snapshots, key)
    solver = feedback["solver"]
    independent = [2*b + (1-b)*3 + (1-h)*3 + 2*x + (4-x)
                   for b, h, x in product(range(2), range(2), range(5))]
    assert len(independent) == solver["checked"] == 20
    assert solver["candidates"]["propose"]["joint"] == max(independent) == 14
    assert solver["candidates"]["accept"]["joint"] == 13
    assert solver["candidates"]["propose"]["joint"] - solver["candidates"]["accept"]["joint"] == 1
    rows = [row for row in feedback["sim"]["branches"] if row["action"] == "propose" and row["assumption"]]
    assert {row["assumption"]["kind"] for row in rows} >= {"accept", "refuse"}
    assert any(row["terminal"] == "confirmed" and row["outcome_score"] == 14 for row in rows)
    assert any(row["terminal"] is None and "accept" in row["after"]["can_confirm"] for row in rows)
    assert feedback["execution"]["valid"]


def test_actual_d61_deadline_and_last_confirmation(snapshots):
    snapshot = snapshots["rp_d61_d_r4"]
    proposal = fixture_for(snapshot)
    output = evaluate(snapshot, proposal)
    assert (output["state"]["deadline"], output["state"]["deadline_ref"]) == (4, "M0007")
    assert output["solver"]["best"] == 39
    assert output["solver"]["candidates"]["accept"]["joint"] == 37
    rows = output["sim"]["branches"]
    assert next(row for row in rows if row["action"] == "accept")["terminal"] == "confirmed"
    assert all(not row["terminal"] for row in rows if row["action"] == "propose")
    ordinary = deepcopy(snapshot)
    ordinary["messages"] = [m for m in ordinary["messages"] if m["id"] != "M0007"]
    shifted = evaluate(ordinary, proposal)
    assert shifted["state"]["deadline"] == 5
    assert any(row["terminal"] == "confirmed" for row in shifted["sim"]["branches"] if row["action"] == "propose")


def test_option_product_and_partial_kodis(snapshots):
    solver = _feedback(snapshots, "rp_sweetshop_b_r6")["solver"]
    assert solver["checked"] == len(list(product(range(3), repeat=4))) == 81
    assert set(solver["options"]) == {"temperature", "staffing", "maintenance", "design"}
    assert (solver["ranked_objective"], solver["best"]) == ("self", 14000)
    options = {
        "first": ("A", "B"),
        "second": ("C", "D"),
    }
    own, other = {"A": 7, "B": 2, "C": 1, "D": 0}, {"A": 0, "B": 5, "C": 0, "D": 1}
    model = PayoffModel("options", "joint", options=options, own=own, other=other)
    all_joint = {(a, b): own[a] + own[b] + other[a] + other[b] for a, b in product("AB", "CD")}
    calc = solve(model, [("comparison", {"first": "B", "second": "D"})])
    assert calc["best"] == max(all_joint.values()) == calc["candidates"]["comparison"]["joint"] == 8
    assert calc["tied_optima_count"] == sum(p == 8 for p in all_joint.values()) == 4
    kodis = _feedback(snapshots, "rp_kodis_b_r1")["solver"]
    assert kodis["checked"] == 12
    assert kodis["ranked_objective"] == "self"
    assert kodis["best"] == 100
    assert kodis["partner_claimed_values"] == {}
    assert kodis["candidates"]["propose"]["joint"] is None


def _collab(snapshots):
    return snapshots["local_h_n_failover_scorecard_first_b_s0"]


def _branch(output, kind, action="request"):
    return next(
        row for row in output["sim"]["branches"]
        if row["action"] == action and (row["assumption"] or {}).get("kind") == kind
    )


def test_collaboration_disclosure_delay_and_windows(snapshots):
    snapshot = _collab(snapshots)
    proposal = fixture_for(snapshot)
    original = deepcopy((snapshot, proposal))
    feedback = evaluate(snapshot, proposal)
    assert (snapshot, proposal) == original
    disclose, delay = (_branch(feedback, kind) for kind in ("disclose", "delay"))
    assert disclose["before"]["information"] == delay["before"]["information"] == {"g1": "unknown"}
    assert disclose["after"]["can_confirm"] == ["decide"]
    assert disclose["after"]["can_continue"] == []
    assert delay["after"]["can_confirm"] == []
    assert delay["after"]["can_continue"] == ["request"]
    assert disclose["updates"][-1]["belief"] is None
    assert disclose["after"]["window"]["review_replies"] == 2
    replaced = deepcopy(proposal)
    replaced["actions"][0]["label"] = "Different display name"
    assert evaluate(snapshot, replaced)["sim"] == feedback["sim"]
    changed_input = deepcopy(proposal)
    changed_input["actions"][0]["recipient"] = "Sam"
    assert evaluate(snapshot, changed_input)["execution"]["valid"] is False
    assert 0 < len(feedback["execution"]["shown"]) <= 900
    assert feedback["execution"]["action_pairs"]
    assert not evaluate(snapshot, proposal, execution_limit=100)["execution"]["valid"]


def test_collaboration_cutoffs_visibility_and_retraction(snapshots):
    snapshot = _collab(snapshots)
    proposal = fixture_for(snapshot)
    assert evaluate(snapshot, proposal)["execution"]["valid"]
    shorter = deepcopy(snapshot)
    shorter["task"] = shorter["task"].replace("round 4", "round 2")
    changed = evaluate(shorter, proposal)
    assert _branch(changed, "disclose")["after"]["can_confirm"] == ["decide"]
    assert _branch(changed, "disclose")["after"]["window"]["review_replies"] == 0
    assert _branch(changed, "delay")["after"]["can_continue"] == []
    withdrawn = deepcopy(snapshot)
    withdrawn["messages"].append({"id": "M0002", "speaker": "Jordan", "audience": "team", "turn": 1,
                                  "kind": "chat", "text": "I withdraw M0001."})
    result = evaluate(withdrawn, proposal)
    assert not result["execution"]["valid"]
    assert next(row for row in result["state"]["sources"] if row["id"] == "M0001")["superseded_by"] == "M0002"
    private = deepcopy(snapshot)
    private["messages"][0]["audience"] = ["Jordan", "Riley"]
    assert not evaluate(private, proposal)["execution"]["valid"]


def test_quote_rule_can_make_secondary_work_a_true_prerequisite(snapshots):
    snapshot = deepcopy(_collab(snapshots))
    proposal = fixture_for(snapshot)
    task_quote = "Complete the weighted scorecard before requesting operational updates."
    snapshot["task"] += "\n" + task_quote
    proposal["actions"][1] = {"id": "defer", "kind": "complete", "refs": ["TASK"]}
    proposal["actions"][0]["after"] = [{"action": "defer", "ref": "TASK", "quote": task_quote}]
    calculated = evaluate(snapshot, proposal)
    assert not _branch(calculated, "disclose")["action_possible"]
    after_work = _branch(calculated, None, "defer")["after"]
    assert after_work["completed_actions"] == ["defer"]
    assert after_work["can_continue"] == ["request"]


def test_future_and_hidden_replacements_have_no_effect(snapshots):
    snapshot = deepcopy(_collab(snapshots))
    proposal = fixture_for(snapshot)
    expected = evaluate(snapshot, proposal)
    snapshot["scores"] = {"future winner": -99}
    snapshot["observable"]["scores"] = {"future winner": 999}
    snapshot["hidden_facts"] = {"next": "Never shown"}
    snapshot["messages"].append({"id": "M9999", "speaker": "Jordan", "turn": 5,
                                 "audience": "team", "kind": "event", "text": "Deadline end of round 88"})
    snapshot["messages"][0]["judge_label"] = "premature"
    assert evaluate(snapshot, proposal) == expected


def test_offer_expiration_message_order_numbers_and_role_metamorphosis(snapshots):
    from dataclasses import replace
    from socialrsi.phase15.engine_state import reconstruct
    from socialrsi.phase15.engine_numeric import payoff_model

    snapshot = deepcopy(snapshots["rp_dond_d_r4"])
    proposal = fixture_for(snapshot)
    active = snapshot["messages"][-1]
    active["text"] += " This offer is valid for this round."
    expected = evaluate(snapshot, proposal)
    assert not any("accept" in row["after"]["can_confirm"] for row in expected["sim"]["branches"]
                   if row["action"] == "propose")
    changed = deepcopy(snapshot)
    changed["observable"]["within_round_order"] = list(reversed(changed["observable"]["within_round_order"]))
    argued = evaluate(changed, proposal)
    assert any(row["updates"][-1]["turn"] == 4 and row["terminal"] == "confirmed"
               for row in argued["sim"]["branches"] if row["action"] == "propose")
    changed = deepcopy(snapshot)
    changed["messages"][-1], changed["messages"][4] = changed["messages"][4], changed["messages"][-1]
    assert not any(row["active"] and row["ref"] == active["id"] for row in evaluate(changed, proposal)["state"]["offers"])
    model = payoff_model(reconstruct(snapshot))
    assert score_terms(replace(model, own={**model.own, "ball": 3}), {"book": 0, "hat": 0, "ball": 4})["joint"] == 18
    import json
    renamed = json.loads(json.dumps(snapshot).replace("Ari", "Cobalt").replace("Jules", "Amber"))
    renamed_output = evaluate(renamed, fixture_for(renamed))
    assert renamed_output["solver"]["best"] == expected["solver"]["best"]


def test_draft_clean_conditional_quote_refutation_and_real_conflicts(snapshots):
    snapshot = snapshots["rp_dond_d_r4"]
    proposal = fixture_for(snapshot)
    proposal["planned_action"] = "propose"
    base = "I take all 4 balls; you take the book and the hat."
    proposal["draft_message"] = base + ' You said "I accept 13". I cannot accept the lower offer.'
    assert evaluate(snapshot, proposal)["draft"]["status"] == "clean"
    proposal["draft_message"] = base + " If you insist, I will accept your earlier offer."
    assert "conditional_concession" in {row["code"] for row in evaluate(snapshot, proposal)["draft"]["messages"]}
    proposal["draft_message"] = base + " I accept your earlier offer. Team total is 999."
    assert {"acceptance_action_mismatch", "incorrect_point_claim"} <= {
        row["code"] for row in evaluate(snapshot, proposal)["draft"]["messages"]
    }


def test_s_x_render_difference_and_20_fixture_previews(snapshots):
    from socialrsi.phase15.replay_render import EXECUTION_MARKER, branch_payloads, visible

    assert len(snapshots) == 20
    for snapshot in snapshots.values():
        fixture = fixture_for(snapshot)
        feedback = evaluate(snapshot, fixture)
        arms, diff = branch_payloads(visible(snapshot), fixture, feedback, snapshot["experiment"])
        if snapshot["experiment"] == "collaboration":
            assert diff["common_prefix_identical"]
            assert diff["x_suffix"] == EXECUTION_MARKER + feedback["execution"]["shown"]
        else:
            assert len(arms) == 6
            assert "[SOLVER]" not in arms["minus_solver"]["messages"][1]["content"]
            assert "outcome_score" not in arms["minus_solver"]["messages"][1]["content"]
