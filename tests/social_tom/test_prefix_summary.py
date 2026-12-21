"""Offline summary tests with small synthetic transcripts and unequal matched coverage."""
from copy import deepcopy
import csv
import hashlib
import json

import pytest

from socialrsi.analysis import social_tom_prefix as p
from socialrsi.runtime.storage import append_jsonl_atomic, save_snapshot


def _rhs(choice, q):
    return dict(action={"action": choice}, reply=None, terminal=False, terminal_score=None,
                termination_reason="open", choice=choice, opponent_choice=1, payoff=choice * 2 - 1,
                p_win=q if choice else 1 - q, switched=bool(choice))


@pytest.fixture
def run(tmp_path, request):
    prior = getattr(request, "param", False)
    arms = {"text_base": {"alias": "A"}, "socialexec_compact": {"alias": "C1"}}
    tasks, cases = [], {}
    for i, (partner, q) in enumerate([("WSLS", 1), ("ToM2", .75)]):
        label = f"p2:rhs_s03:seeker:{partner}:C1:40"
        history = dict(prior_view_count=39, prior_views_sha256=str(i) * 64) if prior else {}
        cases[label] = dict(source_key=f"rhs::v1::rhs_s03::seeker::{partner}::s1::r0::socialexec_compact",
                            original=_rhs(1, q), visible_sha256=str(i) * 64, trace_sha256="a" * 64, **history)
        for rep in range(3):
            pair = f"prefix::{label}::r{rep}"
            for arm, note in arms.items():
                key = f"{pair}::{arm}"
                task = dict(case=label, item_id="rhs_s03", benchmark="rhs", evaluated_seat="seeker",
                            other_roles=partner, repeat=rep, protocol_version="v1", split="screen", env_seed=1,
                            turn=40, model="test", reasoning_effort="low", smoke_probe_bash=False,
                            run_mode="prefix_diagnostic", opening_sha256="f" * 64,
                            pair_key=pair, record_key=key, arm=arm, arm_alias=note["alias"], **history)
                tasks.append(task)
                tested = note["alias"] == "C1"
                if i and rep == 2:
                    if tested:
                        append_jsonl_atomic(tmp_path / "episodes.jsonl", dict(record_key=key, error="interrupted"))
                        append_jsonl_atomic(tmp_path / "requests.jsonl", dict(record_key=key, ok=False, usage={}))
                    continue
                parse = bool(i and tested and rep == 1)
                o = None if parse else _rhs(int(tested) ^ i, q)
                name = hashlib.sha256(json.dumps(key).encode()).hexdigest()[:20]
                path = f"transcripts/{name}.json"
                budget = dict(input_tokens=20, output_tokens=10, reasoning_tokens=5,
                              model_calls=1, tool_calls=int(tested))
                audit = {"bash_audit": [{"policy_event": "install"}] if tested else []}
                turn = dict(round_no=40, seat_name="seeker", repair_attempted=False,
                            error_category="invalid" if parse else "ok", budget=budget, audit=audit)
                save_snapshot(tmp_path / path, dict(**task, outcome=o, turns=[turn]))
                append_jsonl_atomic(tmp_path / "episodes.jsonl",
                                    dict(**task, **budget, outcome=o, parse_failed=parse,
                                         trace=path, repair_attempted=False, bash_calls=int(tested)))
                append_jsonl_atomic(tmp_path / "requests.jsonl", dict(record_key=key, ok=True, usage=budget))
    save_snapshot(tmp_path / "frozen_manifest.json", dict(
        experiment_id="workspace/prefix", benchmark="prefix", split="screen",
        protocol_version="screen_prefix_prior_views_v1" if prior else "screen_prefix_v1",
        model="test", effort="low", run_mode="prefix_diagnostic", arms=list(arms), method_notes=arms,
        keys=[t["record_key"] for t in tasks], episodes=len(tasks), tasks=tasks, paired_units=6,
        extra=dict(cases=cases, scope="one round"),
    ))
    return tmp_path


def _rows(root, name):
    with (root / "out" / f"{name}.csv").open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_equal_case_weight_and_missing_classification(run):
    result = p.summarize(run, run / "out")
    assert result["protocol_version"] == "screen_prefix_v1"
    assert result["planned"] == 12 and result["valid"] == 9
    assert result["all_arms_valid"] == 4 and result["all_arms_completed"] == 5
    assert result["completed_usage"]["input_tokens"] == 200
    assert result["completed_usage"]["output_tokens"] == 100
    assert result["completed_usage"]["policy_calls"] == 5
    assert result["completed_usage"]["docker_queue_measured_calls"] == 0
    assert result["completed_usage"]["docker_queue_wait_s"] is None
    assert result["journal"]["requests"] == 11 and result["journal"]["unknown_usage"] == 1
    assert {row["status"] for row in _rows(run, "issues")} == {"missing", "error", "parse_failed"}
    rows = {(r["partner"], r["metric"]): r for r in _rows(run, "paired")}
    win = rows["ALL", "win"]
    # Three +1 pairs and one -1 pair yield two equally weighted cases.
    assert (win["n"], win["cases"], win["delta"]) == ("4", "2", "0.0")
    assert rows["WSLS", "win"]["delta"] == "1.0"
    assert rows["ToM2", "win"]["delta"] == "-1.0"
    assert rows["ALL", "p_win"]["delta"] == "0.25"
    assert rows["ALL", "input_tokens"]["n"] == "5"  # Include completed parse failures for resource costs.
    assert rows["ALL", "terminal_score"]["n"] == "0" and rows["ALL", "terminal_score"]["delta"] == ""
    assert p.main(["--run-dir", str(run), "--out-dir", str(run / "out"), "--strict"]) == 1


def test_docker_queue_reports_measured_waits_and_preserves_missing(run):
    rows_path = run / "episodes.jsonl"
    rows = list(p.read_jsonl(rows_path))
    for row in rows:
        if row.get("arm_alias") != "C1":
            continue
        selector = row["other_roles"], row["repeat"]
        if selector not in (("WSLS", 0), ("ToM2", 1)):
            continue
        trace_path = run / row["trace"]
        trace = json.loads(trace_path.read_bytes())
        turn, = trace["turns"]
        entries = turn["audit"]["bash_audit"]
        if selector == ("WSLS", 0):
            entries[0]["docker_queue_wait_s"] = 0.0
        else:
            entries[0]["docker_queue_wait_s"] = 0.25
            entries.extend([{"policy_event": "replay", "exit_code": 1, "docker_queue_wait_s": 1.0},
                            {"docker_queue_wait_s": True}, {}])
        row["bash_calls"] = row["tool_calls"] = turn["budget"]["tool_calls"] = len(entries)
        save_snapshot(trace_path, trace)
    rows_path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    out = run / "out"
    result = p.summarize(run, out)
    usage = result["completed_usage"]
    assert (usage["docker_queue_measured_calls"], usage["docker_queue_wait_s"]) == (3, 1.25)
    assert json.loads((out / "summary.json").read_bytes())["completed_usage"] == usage

    rows = {(r["arm"], r["partner"], r["repeat"]): r for r in _rows(run, "samples")}
    zero, failed, legacy, missing = (rows["C1", "WSLS", "0"], rows["C1", "ToM2", "1"],
                                     rows["C1", "WSLS", "1"], rows["C1", "ToM2", "2"])
    assert failed["status"] == "parse_failed"
    columns = ("docker_queue_measured_calls", "docker_queue_wait_s")
    assert [tuple(r[k] for k in columns) for r in (zero, failed, legacy, missing)] == [
        ("1", "0.0"), ("2", "1.25"), ("0", ""), ("", ""),
    ]
    coverage = {(r["arm"], r["partner"]): r for r in _rows(run, "coverage")}
    assert [tuple(coverage[key][k] for k in columns) for key in (("C1", "ALL"), ("C1", "WSLS"), ("A", "ALL"))] == [
        ("3", "1.25"), ("1", "0.0"), ("0", ""),
    ]


@pytest.mark.parametrize("run", [True], indirect=True)
def test_prior_views_protocol_and_audit(run):
    path = run / "frozen_manifest.json"
    manifest = json.loads(path.read_bytes())
    # Identical current views can have different earlier observations.
    for case in manifest["extra"]["cases"].values():
        case["visible_sha256"] = "f" * 64
    save_snapshot(path, manifest)
    result = p.summarize(run, run / "out")
    assert result["protocol_version"] == "screen_prefix_prior_views_v1"
    assert result["valid"] == 9 and not result["repeated_observations"]
    assert [r["prior_view_count"] for r in _rows(run, "reference")] == ["39", "39"]
    for field, value in (("prior_views_sha256", "e" * 64), ("prior_view_count", 40)):
        bad = deepcopy(manifest)
        bad["tasks"][0][field] = value
        save_snapshot(path, bad)
        with pytest.raises(p.BatchValidationError, match="Prior views mismatch"):
            p.summarize(run, run / "out")
    manifest["protocol_version"] = "screen_prefix_v1"
    save_snapshot(path, manifest)
    with pytest.raises(p.BatchValidationError, match="Unexpected prior views"):
        p.summarize(run, run / "out")


def test_frozen_grid_and_duplicate_audit(run):
    path = run / "frozen_manifest.json"
    manifest = json.loads(path.read_bytes())
    bad = deepcopy(manifest)
    bad["tasks"].pop()
    bad["keys"].pop()
    bad["episodes"] -= 1
    save_snapshot(path, bad)
    with pytest.raises(p.BatchValidationError, match="grid"):
        p.summarize(run, run / "out")
    save_snapshot(path, manifest)
    (run / "cases.txt").write_text("unexpected", encoding="utf-8")
    with pytest.raises(p.BatchValidationError, match="selectors"):
        p.summarize(run, run / "out", run / "cases.txt")
    episodes = run / "episodes.jsonl"
    append_jsonl_atomic(episodes, next(p.read_jsonl(episodes)))
    with pytest.raises(p.BatchValidationError, match="Duplicate"):
        p.summarize(run, run / "out")


def test_wrong_simultaneous_choice_rejected(run):
    path = run / "frozen_manifest.json"
    manifest = json.loads(path.read_bytes())
    ref = next(iter(manifest["extra"]["cases"].values()))["original"]
    ref.update(opponent_choice=0, payoff=-1)
    save_snapshot(path, manifest)
    with pytest.raises(p.BatchValidationError, match="simultaneous"):
        p.summarize(run, run / "out")


def test_ct_counteroffer_is_open_and_direct_accept_has_no_partner_turn():
    task = dict(case="ct", benchmark="ct", turn=4, evaluated_seat="P1")
    o = dict(terminal=False, terminal_score=None, termination_reason="open", deal_reached=False,
             focal_gain=600, other_gain=50, action=dict(outcome="propose", player="P1", action_idx=4),
             reply=dict(outcome="propose", player="P0", action_idx=5))
    result = p._outcome(task, o, o)
    assert result["open_after_reply"] and result["partner_counter"] and result["terminal_score"] is None
    o.update(reply=None, terminal=True, terminal_score=596, termination_reason="deal_accepted", deal_reached=True)
    o["action"]["outcome"] = "accept"
    result = p._outcome(task, o, o)
    assert result["accept"] and result["deal_reached"] and result["partner_accept"] is None
    o["terminal_score"] = 600
    with pytest.raises(p.BatchValidationError, match="settlement"):
        p._outcome(task, o, o)


def test_hanabi_conditional_rates_and_lost_card():
    task = dict(case="hanabi", benchmark="hanabi", turn=5, evaluated_seat="P0")
    event = dict(player="P0", turn=5, move={"action_type": "PLAY"}, life_lost=True,
                 critical_discard=True, life_tokens=0, information_tokens=2, fireworks={"G": 1})
    o = dict(action=event, reply=None, terminal=True, terminal_score=0, termination_reason="life_exhausted",
             focal_miss=True, partner_miss=None, life_delta=-1, info_delta=0, critical_discards=1,
             focal_points=0, partner_points=None)
    result = p._outcome(task, o, o)
    assert result["misses"] == 1 and result["partner_miss"] is None and result["critical_discards"] == 1
    assert result["points"] == 0 and result["partner_points"] is None
