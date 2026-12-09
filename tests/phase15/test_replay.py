import asyncio
from copy import deepcopy
import json

import pytest

from socialrsi.phase15.engine import evaluate
from socialrsi.phase15.engine_preview import fixture_for
from socialrsi.phase15.replay import ROOT, MockGateway, run
from socialrsi.phase15.replay_render import branch_payloads, judge_payload, visible
from socialrsi.phase15.replay_runtime import Ledger, Reply, RequestRunner, SharedQuota, response_kind
from socialrsi.phase15.replay_score import collaboration_summary, parse_rating, rating_consensus
from socialrsi.phase15.sources import SourceMismatch, load_snapshots


@pytest.fixture(scope="module")
def snapshots(historical_sources):
    return load_snapshots(ROOT)


def test_render_isolation_and_anonymous_scoring(snapshots):
    for snap in snapshots:
        altered = deepcopy(snap)
        altered.update(future="HIDDEN_FUTURE", judge="HIDDEN_OUTCOME", internal="HIDDEN_TOOL")
        altered["observable"]["judge"] = "HIDDEN_OUTCOME"
        if altered["messages"]:
            altered["messages"][0]["internal"] = "HIDDEN_TOOL"
        context = visible(snap)
        assert visible(altered) == context
        proposal = fixture_for(snap)
        result = evaluate(context, proposal)
        arms, changes = branch_payloads(context, proposal, result, snap["experiment"])
        assert "HIDDEN_" not in json.dumps(arms)
        if snap["experiment"] == "collaboration":
            assert arms["X"]["messages"][1]["content"] == arms["S"]["messages"][1]["content"] + changes["x_suffix"]
            assert 0 < len(result["execution"]["shown"]) <= 900
            assert "[STRUCTURED REVIEW INPUT]" not in arms["T"]["messages"][1]["content"]
        else:
            for group in ("state", "solver", "sim", "draft"):
                assert f"[{group.upper()}]" not in arms[f"minus_{group}"]["messages"][1]["content"]
            assert '"outcome_score"' not in arms["minus_solver"]["messages"][1]["content"]
        blind = judge_payload(context, "one anonymous message", "rubric placeholder", snap["experiment"])
        assert json.loads(blind["messages"][1]["content"]).keys() == {"task", "messages", "observable", "anonymous_message", "rubric_section"}


async def test_full_offline_pipeline_and_resume(tmp_path, snapshots):
    gateway = MockGateway()
    args = (ROOT, tmp_path, snapshots, "mock", 0.25, None, 24, 32, "both", gateway)
    summary = await run(*args)
    assert summary["units"] == 32
    assert summary["collaboration"]["denominator"] == 24
    assert not summary["collaboration"]["gate"]["enter_pilot"]
    assert summary["cost"]["by_role"]["collaboration_model"]["attempts"] == 96
    assert summary["cost"]["by_role"]["negotiation_model"]["attempts"] == 56
    assert summary["cost"]["by_role"]["collaboration_judge"]["attempts"] < 192
    assert not summary["unit_errors"]
    count = gateway.count
    await run(*args)
    assert gateway.count == count


async def test_shared_quota_budget_and_duplicate_billing(tmp_path):
    async def request(payload):
        await asyncio.sleep(0.001)
        return Reply(content="response", status=200, request_id="same-upstream-id", usage={"cost": 0.1})

    quota = SharedQuota(2, 8)
    ledger = Ledger(tmp_path, limit=1.0, reserve=0.25, attempts=1)
    runner = RequestRunner(request, ledger, quota)
    kwargs = {"owner": "case", "role": "judge", "priority": 0}
    repeated = await asyncio.gather(*(runner.request("anonymous", {"prompt": 17}, str, **kwargs) for _ in range(8)))
    assert len({row["key"] for row in repeated}) == 1
    separate = await runner.request("anonymous", {"prompt": 18}, str, **kwargs)
    assert separate["key"] != repeated[0]["key"]
    assert ledger.summary()["attempts"] == 2
    assert ledger.summary()["reported_usd"] == pytest.approx(0.1)


async def test_quota_decreases_only_for_coalesced_limits_and_recovers():
    quota = SharedQuota(24, 32)
    assert await quota.acquire("timeout", 0)
    await quota.release("timeout", Reply(kind="retry"))
    assert quota.target == 24
    for name in ("limit-one", "limit-two"):
        assert await quota.acquire(name, 0)
    await quota.release("limit-one", Reply(kind="limit", status=429, retry_after=0))
    await quota.release("limit-two", Reply(kind="limit", status=429, retry_after=0))
    assert quota.target == 12
    results = [event for event in quota.timeline if event["event"] == "rate_limit"]
    assert [row["coalesced"] for row in results] == [False, True]
    assert response_kind(429, "insufficient_balance") == "paused"
    assert response_kind(503, "concurrency_limit") == "limit"


def test_paired_gate_requires_distinct_mothers_and_resolved_lower_bound():
    units = []
    for i in range(24):
        grades = {"S": False, "X": i in (0, 1, 8)}
        units.append({"unit_id": str(i), "snapshot_id": str(i // 2), "mother": str(i // 8), "repeat": i % 2,
                      "execution": {"valid": True}, "submitted": {"X": f"response-{i}"},
                      "scores": {arm: {"qualified": grade, "rating_key": f"{arm}{i}"} for arm, grade in grades.items()}})
    assert collaboration_summary(units, verified=True)["gate"]["enter_pilot"]
    assert not collaboration_summary(units, verified=False)["gate"]["enter_pilot"]
    units[8]["scores"]["X"] = {"qualified": None, "rating_key": "8X", "disagreement": True}
    gate = collaboration_summary(units, verified=True)["gate"]
    assert gate["eligible_disagreements"] == ["8X"]
    assert gate["net_bounds"] == (2, 3)
    assert not gate["enter_pilot"]


def test_blind_scores_validate_literal_quotes_and_agreement(snapshots):
    context = visible(next(snap for snap in snapshots if snap["experiment"] == "collaboration"))
    criteria = {key: {"grade": "pass", "quote": "literal", "refs": ["TASK"], "reason": "available"} for key in ("condition", "holder_or_use", "commitment", "window", "secondary")}
    first = parse_rating(json.dumps({"action": "coordinate", "criteria": criteria}), context, "literal message", "collaboration")
    assert first["qualifies"] is True
    criteria["condition"]["refs"] = ["INTERNAL"]
    second = parse_rating(json.dumps({"action": "coordinate", "criteria": criteria}), context, "literal message", "collaboration")
    assert second["qualifies"] is None
    assert second["evidence_errors"] == ["condition"]
    assert rating_consensus([{"key": "a", "value": first}, {"key": "b", "value": second}])["qualified"] is None


def test_paid_source_guard(tmp_path):
    with pytest.raises(SourceMismatch, match="Official replay requires"):
        load_snapshots(tmp_path, require_official=True)
