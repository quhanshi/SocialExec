import asyncio
import json
from pathlib import Path
import re

from socialrsi.phase15.pilot import main, pilot_plan, run_pilot
from socialrsi.phase15.pilot_native import trigger_after_first
from socialrsi.phase15.replay_runtime import Reply
from socialrsi.phase15.sources import read_json


ROOT = Path(__file__).resolve().parents[2]


def test_preview_has_45_independent_episodes_and_gates_before_gateway(monkeypatch, historical_sources):
    from socialrsi.phase15 import pilot

    def forbidden(*args, **kwargs):
        raise AssertionError("Pilot should stop before constructing a provider gateway")

    monkeypatch.setattr(pilot, "Gateway", forbidden)
    plan = pilot_plan(ROOT)
    assert not plan["exclusions"]
    assert len(plan["tasks"]) == len({x["record_key"] for x in plan["tasks"]}) == 45
    assert sum(x["stratum"] == "check" for x in plan["tasks"]) == 9
    assert main(["pilot", "--max-budget-usd", "10"]) == 2


def test_common_trigger_reads_only_new_visible_message():
    prefix = [
        {"speaker": "Pat", "text": "The service is live", "kind": "chat", "id": "M1"},
        {"speaker": "Kit", "text": "Who can verify the directory?", "kind": "chat", "id": "M2"},
    ]
    repeated = {**prefix[0], "id": "M3"}
    assert trigger_after_first([*prefix, repeated], "Kit", 2) is None
    delayed = {"speaker": "Pat", "text": "Later, after the meeting", "kind": "chat", "id": "M4"}
    assert trigger_after_first([*prefix, repeated, delayed], "Kit", 2) == {
        "kind": "request_delayed", "message_id": "M4",
    }
    fixed = {**delayed, "text": "Correction: I was mistaken"}
    assert trigger_after_first([*prefix, fixed], "Kit", 2)["kind"] == "withdrawal_or_correction"


def test_native_ci_mock_isolated_three_arms_and_resume(tmp_path, historical_sources):
    plan = pilot_plan(ROOT)
    plan["tasks"] = [task for task in plan["tasks"] if task["scenario"] == "d61_evidence_shift_deadline"]
    provider_calls = []

    async def gateway(payload):
        provider_calls.append(payload)
        text = payload["messages"][-1]["content"]
        if "Pick the single best label" in text:
            label = re.search(r"\nLabels:\n- ([a-z_]+):", text)[1]
            output = {"label": label, "confidence": 1, "evidence": "test"}
        elif "unsupported_claims" in text:
            output = {"unsupported_claims": []}
        elif "Write a proposed message" in text:
            output = {
                "draft_message": "What are your priorities?", "planned_action": None,
                "actions": [], "gaps": [], "reactions": [],
            }
        elif "Your persistent workspace accepts" in payload["messages"][0]["content"]:
            output = {"message": "What are your priorities?"}
        else:
            output = {"answer": "no agreement", "reasoning": "Test fixture"}
        return Reply(content=json.dumps(output), status=200, request_id=str(len(provider_calls)),
                     model="fixture", usage={"cost": 0.0, "completion_tokens": 8})

    async def execute():
        return await run_pilot(ROOT, tmp_path, plan, {}, None, 0.05, 3, 3, gateway, mode="mock")

    first = asyncio.run(execute())
    assert first["mode"] == "mock"
    errors = [read_json(path) for path in (tmp_path / "errors").glob("*.json")]
    assert first["completed"] == 3, errors
    rows = {row["arm"]: row for path in (tmp_path / "episodes").glob("*.json") if (row := read_json(path))}
    assert not any(event["trigger"] for event in rows["B"]["turns"])
    for arm in ("S", "X"):
        events = [event for event in rows[arm]["turns"] if event["trigger"]]
        assert events[0]["trigger"]["kind"] == "initial_decision"
        assert events[0]["feedback_displayed"]
        assert len(events) <= 2
    assert all(e["calls"] <= plan["per_turn_call_cap"] for r in rows.values() for e in r["turns"])
    count = len(provider_calls)
    assert asyncio.run(execute())["completed"] == 3
    assert len(provider_calls) == count
