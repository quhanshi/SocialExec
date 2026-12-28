from copy import deepcopy
import json

import pytest

from socialrsi.phase15.mechanism_engine import evaluate as archived_evaluate
from socialrsi.phase15.mechanism_scoped import evaluate
from socialrsi.phase15.replay_render import visible
from socialrsi.phase15.replay_runtime import fingerprint
from socialrsi.phase15.sources import ROOT, read_json


@pytest.fixture
def archived():
    audit = ROOT / "docs/archive/phase15/audit/coordination_check"
    unit = read_json(audit / "live_v1/units/coord_failover_s2_r2.json")
    prefix = next(row for row in read_json(audit / "prefixes.json")["snapshots"]
                  if row["snapshot_id"] == unit["snapshot_id"])
    return visible(prefix), unit["proposal"], unit["feedback_sha256"]


def binding(result, decision="decide_alpha"):
    return result["mechanism"]["evidence_bindings"][decision]


def decision_branch(result, action="decide_alpha"):
    return next((row for row in result["mechanism"]["branches"] if row["action"] == action), None)


def with_answer(context, proposal, text, effect, gap=0, speaker="Jordan"):
    updated = deepcopy(context)
    draft = deepcopy(proposal)
    updated["messages"].append({
        "id": "M0999", "speaker": speaker, "text": text,
        "audience": "team", "turn": updated["observable"]["turn"], "kind": "chat",
    })
    draft["gaps"][gap]["answer"] = {"ref": "M0999", "quote": text, "effect": effect}
    return updated, draft


def test_frozen_wrong_option_branch_reproduces_then_fails_closed(archived):
    context, proposal, archived_hash = archived
    old = archived_evaluate(context, proposal)
    assert fingerprint(old) == archived_hash
    assert old["execution"]["valid"]
    assert "enables decide_alpha" in old["execution"]["shown"]
    fixed = evaluate(context, proposal)
    assert not fixed["execution"]["valid"]
    assert binding(fixed)["status"] == "unknown"
    assert binding(fixed)["requirements"]["g_beta_egress"]["option"] == "Datacenter Beta"
    proposal["actions"][3]["option"] = "Datacenter Alpha"
    scoped = evaluate(context, proposal)
    assert not scoped["execution"]["valid"]
    assert binding(scoped)["status"] == "mismatch"


def test_same_option_conditional_and_observed_positive(archived):
    context, proposal, _ = archived
    proposal["actions"][3]["option"] = "Datacenter Beta"
    result = evaluate(context, proposal)
    assert binding(result)["status"] == "matched"
    assert binding(result)["requirements"]["g_beta_egress"]["answer_status"] == "missing"
    assert not decision_branch(result)
    assert result["execution"]["valid"]
    assert any(row["subject_to_reply"] == ["decide_alpha"] for row in result["mechanism"]["comparisons"])
    context, proposal = with_answer(context, proposal, "Beta can reach external networks; its egress is stable.", "supports")
    grounded = evaluate(context, proposal)
    assert binding(grounded)["requirements"]["g_beta_egress"]["answer_status"] == "supports"
    assert decision_branch(grounded)
    assert not any(row.get("gap") == "g_beta_egress" for row in grounded["mechanism"]["branches"])


@pytest.mark.parametrize(
    ("text", "effect", "answer_status"),
    [
        ("Beta cannot reach external networks.", "blocks", "blocks"),
        ("Beta cannot reach external networks.", "supports", "contradictory"),
        ("Beta egress is unverified.", "supports", "unknown"),
        ("Alpha has stable external connectivity.", "supports", "mismatch"),
        ("External connectivity is stable.", "supports", "unknown"),
        ("Beta's meeting room is available until 17:00.", "supports", "unlinked_condition"),
    ],
)
def test_answer_scope_and_polarity_are_checked(archived, text, effect, answer_status):
    context, proposal, _ = archived
    proposal["actions"][3]["option"] = "Datacenter Beta"
    context, proposal = with_answer(context, proposal, text, effect)
    result = evaluate(context, proposal)
    assert binding(result)["requirements"]["g_beta_egress"]["answer_status"] == answer_status
    assert not decision_branch(result)


def test_repeated_evidence_does_not_satisfy_distinct_prerequisites(archived):
    context, proposal, _ = archived
    decision = proposal["actions"][3]
    decision["option"] = "Datacenter Beta"
    decision["requires"].append("g_beta_patch_mitigation")
    context, proposal = with_answer(context, proposal, "Beta can reach external networks; its egress is stable.", "supports")
    result = evaluate(context, proposal)
    assert binding(result)["status"] == "matched"
    assert not decision_branch(result)
    assert result["execution"]["valid"]
    assert all(row["gap"] == "g_beta_patch_mitigation" for row in result["mechanism"]["comparisons"])
    proposal["gaps"][1]["holders"].append({"role": "Jordan", "refs": ["M0999"]})
    proposal["gaps"][1]["answer"] = deepcopy(proposal["gaps"][0]["answer"])
    duplicated = evaluate(context, proposal)
    assert not decision_branch(duplicated)
    statuses = [row["answer_status"] for row in binding(duplicated)["requirements"].values()]
    assert statuses == ["supports", "unlinked_condition"]
    proposal["gaps"][1]["question"] = "Can Beta reach external networks, and has its separate route been verified?"
    duplicated = evaluate(context, proposal)
    assert not decision_branch(duplicated)
    assert not duplicated["execution"]["valid"]
    statuses = [row["answer_status"] for row in binding(duplicated)["requirements"].values()]
    assert statuses == ["duplicate", "duplicate"]


def test_option_scope_does_not_use_names_of_internal_actions(archived):
    context, proposal, _ = archived
    proposal["actions"][3]["id"] = "action_17"
    proposal["actions"][3]["option"] = "Datacenter Beta"
    renamed = json.dumps([context, proposal], ensure_ascii=False)
    renamed = renamed.replace("Datacenter Alpha", "海桐站").replace("Datacenter Beta", "梧桐站").replace("Datacenter Gamma", "紫藤站")
    renamed = renamed.replace("Alpha", "海桐站").replace("Beta", "梧桐站").replace("Gamma", "紫藤站")
    context, proposal = json.loads(renamed)
    assert binding(evaluate(context, proposal), "action_17")["status"] == "matched"
    proposal["actions"][3]["option"] = "海桐站"
    assert binding(evaluate(context, proposal), "action_17")["status"] == "mismatch"
    proposal["gaps"][0]["question"] = "梧桐站目前的连通性是否稳定？"
    assert binding(evaluate(context, proposal), "action_17")["status"] == "mismatch"
    proposal["gaps"][0]["question"] = "目前的连通性是否稳定？"
    assert binding(evaluate(context, proposal), "action_17")["status"] == "unknown"
