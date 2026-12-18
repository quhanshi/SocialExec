"""Offline verification of paired snapshots, scoring, arm separation and usage."""
from itertools import combinations
from pathlib import Path
from threading import BoundedSemaphore
from types import SimpleNamespace
import json

import pytest

from socialrsi.workspace.shell_backend import ShellExecResult


@pytest.fixture
def pilot(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "experiments/workspace/bash"))
    import deepseek
    return deepseek


def test_balanced_assignment_and_prefixes(pilot):
    plan = pilot.plan(False)
    keys = {t.record_key for t in plan}
    assert len(plan) == len(keys) == 72
    assert plan == pilot.plan(False)
    assert not keys.intersection(t.record_key for t in pilot.plan(True))
    assert sum(len(pilot.CASES[t.scenario]) for t in plan) == 192
    for turns in pilot.CASES.values():
        before = []
        for index, turn in enumerate(turns, 1):
            events = turn.view["events"]
            assert turn.view["context"]["round"] == index
            assert events[:len(before)] == before and len(events) > len(before)
            assert all(e["id"] == i for i, e in enumerate(events, 1))
            before = events


def test_guest_inputs_are_exactly_visible_task_and_records(pilot):
    import deepseek_reuse
    from socialrsi.workspace.shell import input_files, public_text
    for case, rounds in (pilot.CASES | deepseek_reuse.CASES).items():
        instructions = []
        offset = 0
        for turn in rounds:
            events = turn.view["events"]
            suffix = "\n" + public_text(events[offset:])
            assert turn.prompt.endswith(suffix)
            instructions.append(turn.prompt.removesuffix(suffix))
            offset = len(events)
            files = input_files(**turn.view)
            assert files["task.md"].decode() == "\n\n".join(instructions)
            assert files["transcript.txt"].decode() == public_text(events)
            ctx = json.loads(files["context.json"])
            assert "expected" not in ctx
            if case in ("09", "10", "13", "14", "15", "16"):
                assert ctx["costs"] == json.loads(instructions[0].split("固定为 ")[1])
                assert ctx["required"] == list(range(1, 10))
                ws = pilot.ws_for(pilot.Task(case, "B", 1))
                ws.begin_turn(**turn.view)
                assert "required[0]=1" in ws.turn_hint()
            if case in ("11", "12", "17", "18", "19", "20"):
                assert (ctx["team_size"], ctx["min_capacity"], ctx["min_cold"]) == (3, 76, 20)
                assert events[0]["speaker"] == "A" and len(events[0]["text"].split()) == 3


def test_independent_answers_from_public_records(pilot):
    import deepseek_reuse
    schedule = deepseek_reuse.plan()
    roster = deepseek_reuse.plan(roster_only=True)
    assert len({t.record_key for t in roster}) == len(roster) == 24
    assert all(t.arm != "A" for t in roster)
    assert len({t.record_key for t in schedule}) == 40
    cases = pilot.CASES | deepseek_reuse.CASES
    for number in ["04", *(str(i).zfill(2) for i in range(9, 21))]:
        turns = cases[number]
        for turn in turns:
            records = turn.view["events"]
            if number in ("11", "12") or int(number) >= 17:
                offers = {r["speaker"]: r["text"] for r in records}
                valid = []
                for group in combinations(sorted(offers), 3):
                    if any(offers[x] == "撤回" for x in group):
                        continue
                    sums = [sum(int(offers[x].split()[i]) for x in group) for i in range(3)]
                    if sums[0] >= 76 and sums[1] >= 20:
                        valid.append((sums[2], group))
                assert list(min(valid)[1]) == turn.expected
                continue
            last = {}
            for row in records:
                name, change = row["text"].split()
                last[name, change[1]] = change[0]
            people = sorted({p for p, key in last})
            if number == "04":
                target, n, prices = "ABCDEF", 2, {}
            else:
                target, n = "123456789", 3
                prices = json.loads(turns[0].prompt.splitlines()[0].split("固定为 ")[1])
            feasible = [g for g in combinations(people, n)
                        if all(any(last.get((p, key)) == "+" for p in g) for key in target)]
            if number == "04":
                assert ["+".join(g) for g in feasible] == turn.expected
            else:
                minimum = min(sum(prices[p] for p in g) for g in feasible)
                assert list(next(g for g in feasible if sum(prices[p] for p in g) == minimum)) == turn.expected


@pytest.mark.parametrize("arm", ["A", "B", "C"])
def test_private_tools_arms_and_usage(pilot, arm):
    scheduler = SimpleNamespace(docker_semaphore=BoundedSemaphore(1))
    seen = []

    class Dummy:
        def run(self, command, files, inputs, library):
            assert ("w/__init__.py" in library) == (arm == "C")
            assert set(inputs) == {"events.jsonl", "history.json", "context.json", "task.md", "transcript.txt"}
            return ShellExecResult(command, "private", "", 0, False, False, 1), {"test.py": b"print(1)"}

    def fake(model, system, history, *, tools, **kwargs):
        seen.append(history)
        assert kwargs["reasoning_effort"] == "low"
        assert bool(tools) == (arm != "A")
        result = {"usage": {"input_tokens": 100, "output_tokens": 5}}
        if tools and history[-1]["role"] == "user":
            assert "private" not in str(history)
            return dict(result, tool_calls=[dict(id="1", name="bash", input={"command": "ls"})],
                        reasoning_content="internal field")
        if tools:
            assert history[-2]["reasoning_content"] == "internal field"
        return dict(result, text='{"answer":["WAIT"],"note":"OK"}')

    record = pilot.play(pilot.Task("01", arm, 1), fake, scheduler, Dummy())
    assert "internal field" not in json.dumps(record)
    assert len(seen) == (2 if arm == "A" else 4)
    assert record["input_tokens"] == 100 * len(seen)
    assert record["output_tokens"] == 5 * len(seen)
    assert ("test.py" in record["turns"][1]["workspace_hint"]) == (arm != "A")
    assert [t["correct"] for t in record["turns"]] == [True, False]
    assert all(t["budget"]["total_tokens"] == (105 if arm == "A" else 210) for t in record["turns"])
    assert not record["passed"]


def test_price_scenarios_do_not_charge_reasoning_twice(pilot):
    import measure
    baseline = {"input_tokens": 80, "output_tokens": 30, "reasoning_tokens": 20, "passed": 2}
    group = {"input_tokens": 120, "output_tokens": 20, "reasoning_tokens": 10, "passed": 2}
    rates = measure.prices(group, baseline)
    assert rates["units_4x"] == 200 and rates["delta_pct_4x"] == 0
    assert rates["units_5x"] == 220 and rates["delta_pct_5x"] == -4.35
    assert rates["units_per_pass_5x"] == 110
    assert measure.prices(dict(group, passed=0), baseline)["units_per_pass_4x"] == ""
    rows = [dict(batch="main", case="01", arm=a, repeat=1, **counts)
            for a, counts in zip("ABCD", [baseline, group, group, group])]
    assert measure.paired_summary(rows)[1]["units_5x"] == 220
    with pytest.raises(ValueError, match="Unpaired"):
        measure.paired_summary(rows[:2])


def test_diagnostics_only_count_previous_command_when_executed(pilot):
    import measure
    record = dict(record_key="k", arm="B")
    turn = dict(turn=2, correct=True, public="ok", calls=[dict(text_diagnostics={
        "raw_chars": 2, "clean_chars": 2, "contains_dsml": False})], audit=[],
        budget=dict(input_tokens=43, output_tokens=10, reasoning_tokens=7, step_limit_fallback=True))
    for command, status, hit in [("cat _runs/previous.sh", 0, 0), ("bash _runs/previous.sh", 1, 0),
                                 ("cd /work && bash _runs/previous.sh", 0, 1)]:
        turn["audit"] = [dict(command=command, exit_code=status)]
        row = measure.turn_stats(record, turn)
        assert (row["previous_replay"], row["non_reasoning_output"], row["fallback"]) == (hit, 3, 1)
    assert not measure.previous_replay(dict(command="cat > _runs/previous.sh; bash _runs/previous.sh", exit_code=0))
    assert not measure.previous_replay(dict(command="bash _runs/previous.sh 2>&1 | tail", exit_code=0,
                                            stdout="Traceback (most recent call last)"))


def test_resumed_accounting_separates_incomplete_attempt(tmp_path, pilot):
    import measure
    records = [{"record_key": "16-B-1", "error": "StreamInterruptedError"}, {"record_key": "16-B-1"}]
    requests = [dict(record_key="16-B-1", ok=ok, attempt_id=scope)
                for ok, scope in ((True, "a"), (False, "a"), (True, "b"))]
    def put(name, values):
        (tmp_path / name).write_text("\n".join(map(json.dumps, values)), encoding="utf8")
    put("episodes.jsonl", records)
    put("requests.jsonl", requests)
    assert measure.completed_records(tmp_path) == (records[1:], requests[2:], requests[:2])
    put("episodes.jsonl", records[:1])
    with pytest.raises(ValueError, match="Unresolved"):
        measure.completed_records(tmp_path)
