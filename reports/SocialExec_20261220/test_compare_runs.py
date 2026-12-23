"""Synthetic full-game comparisons. No engines, network or original transcripts needed."""
import csv
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_runs as cr
from socialrsi.runtime.storage import append_jsonl_atomic, save_snapshot


def build(root, statuses=None):
    statuses = statuses or {}
    tasks = []
    common = dict(benchmark="ct", run_mode="screen_live", protocol_version="ct_v2", split="screen", model="fake")
    arms = ["text_base", "new_method"]
    for j, (item, seat, gain) in enumerate([("a", "P0", 100), ("a", "P1", 100), ("b", "P0", -50)]):
        pair = f"ct::ct_v2::{item}::{seat}::ToM0::s0::r0"
        for arm, alias in zip(arms, ("A", "S3")):
            key = pair + "::" + arm
            t = dict(**common, record_key=key, pair_key=pair, item_id=item, evaluated_seat=seat, other_roles="ToM0",
                     env_seed=0, repeat=0, opening_sha256=item, arm=arm, arm_alias=alias, reasoning_effort="low")
            tasks.append(t)
            status = statuses.get((j, alias), "valid")
            if status == "missing":
                continue
            if status == "retried":
                append_jsonl_atomic(root / "episodes.jsonl", dict(record_key=key, error="connection"))
                append_jsonl_atomic(root / "requests.jsonl", dict(record_key=key, ok=False, usage={}))
            delta = 100 + (gain if alias == "S3" else 0)
            end = dict(kind="ct_terminal", actions_count=2, evaluated_final_utility=300+delta, parse_failed=False,
                       withdrew=False, agreement_reached=True)
            events = [dict(kind="ct_action", action_idx=i) for i in (1, 2)] + [end]
            n = 1 if alias == "A" else 2
            budget = dict(model_calls=n, tool_calls=n-1, input_tokens=n*10, output_tokens=n*5, reasoning_tokens=n*3)
            calls = [dict(input_tokens=10, output_tokens=5, reasoning_tokens=3)] * n
            turn = dict(round_no=1, decision_elapsed_s=1, repair_attempted=False, budget=budget,
                        call_records=calls, audit={"bash_audit": [{"elapsed_s": .1}] * (n-1)})
            trace = f"transcripts/{j}{alias}.json"
            save_snapshot(root / trace, dict(**t, metadata=dict(evaluated_initial_utility=300),
                                             events=events, turns=[turn]))
            result = dict(**t, **budget, trace=trace, primary_score=None if status == "invalid" else delta-2,
                          effective_decisions=1, elapsed_s=2)
            if status == "tampered":
                result["primary_score"] = 12345
            append_jsonl_atomic(root / "episodes.jsonl", result)
            if status == "duplicate":
                append_jsonl_atomic(root / "episodes.jsonl", result)
    save_snapshot(root / "frozen_manifest.json", dict(**common, effort="low", experiment_id="workspace/ct",
                  arms=arms, tasks=tasks, keys=[t["record_key"] for t in tasks], episodes=len(tasks), paired_units=3))
    return root


def read(folder, name):
    with (folder / (name + ".csv")).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def test_bootstrap_trim_and_overhead(tmp_path: Path):
    root = build(tmp_path / "r", {(0, "A"): "retried"})
    out = tmp_path / "results"
    result = cr.compare([root], out, aliases={"new_method": "S4"}, draws=500)
    assert result["valid"] == 6
    row, = [r for r in read(out, "comparisons") if r["partner"] == "ALL"]
    assert row["arm"] == "S4" and row["items"] == "2" and row["n"] == "3"
    assert (row["wins"], row["ties"], row["losses"]) == ("2", "0", "1")
    assert (float(row["mean_delta"]), float(row["median_delta"])) == (50, 100)
    assert float(row["trimmed_delta"]) == float(row["equal_item_delta"]) == 25
    assert (float(row["bootstrap_low"]), float(row["bootstrap_high"])) == (-50, 100)
    assert row["tied_extremes"] == "2"
    assert len(read(out, "pairs")) == 3
    extra = next(r for r in read(out, "paired_metrics") if r["metric"] == "extra_input_tokens")
    assert float(extra["delta"]) == 10
    issue, = read(out, "issues")
    assert issue["status"] == "valid" and issue["error_rows"] == issue["unknown_usage"] == "1"
    assert issue["unpriced"] == "1" and issue["known_usd"] == ""


def test_no_cross_batch_completion_and_bad_rows(tmp_path: Path):
    r1 = build(tmp_path / "one" / "r", {(0, "A"): "missing", (1, "A"): "duplicate", (2, "A"): "invalid"})
    r2 = build(tmp_path / "two" / "r", {(0, "S3"): "missing", (1, "S3"): "tampered"})
    out = tmp_path / "results"
    rc = cr.main(["--run", str(r1), "--run", str(r2), "--out-dir", str(out),
                  "--pair", "S3:A", "--strict", "--draws", "100"])
    assert rc == 1
    a, b = [r for r in read(out, "comparisons") if r["partner"] == "ALL"]
    assert a["run"] != b["run"] and (a["n"], b["n"]) == ("0", "1")
    assert a["missing"] == a["duplicate"] == a["invalid_score"] == b["invalid_trace"] == "1"
    assert a["mean_delta"] == b["bootstrap_low"] == b["trimmed_delta"] == ""
    assert float(b["mean_delta"]) == 50
    with pytest.raises(ValueError, match="collision"):
        cr.compare([r1], out, aliases={"S3": "A"})


def test_rhs_probabilities_switch_and_hanabi_life_exhaustion():
    events = [dict(kind="rhs_round", round=i, seeker_action=0, hider_action=i%2, q_truth=.8,
                   eval_payoff=1 if i%2 else -1) for i in range(1, 51)]
    events.append(dict(kind="rhs_terminal", parse_failed=False, cumulative_payoff=0))
    row, detail = cr.game_stats("rhs", "hider", {"events": events})
    assert row["switch_rate"] == 1 and detail[0]["switched"] is None
    assert row["win_rate"] == .5 and detail[0]["p_win"] == pytest.approx(.2) and detail[1]["p_win"] == .8
    moves = []
    for i, (action, life) in enumerate([("REVEAL_RANK", 3), ("PLAY", 2), ("PLAY", 2), ("PLAY", 1), ("PLAY", 0)], 1):
        moves.append(dict(kind="hanabi_move", player="P0" if i%2 else "P1", turn=i, move={"action_type": action},
                          life_lost=i in (2, 4, 5), critical_discard=i == 5, life_tokens=life, fireworks={"G": int(i>=3)}))
    moves.append(dict(kind="hanabi_terminal", parse_failed=False, team_score=0, life_exhausted=True, fireworks_total=1))
    row, detail = cr.game_stats("hanabi", "P0", {"events": moves})
    assert row["score"] == 0 and row["focal_points"] == row["fireworks"] == 1
    assert row["partner_misses"] == 2 and row["after_hint_misses"] == row["critical_discards"] == 1
    assert detail[1]["after_focal_hint"] == 1


def test_replay_without_model_or_extra_calls():
    budget = dict(model_calls=0, tool_calls=1, input_tokens=0, output_tokens=0, reasoning_tokens=0)
    replay = dict(policy_event="replay", submission="accepted", elapsed_s=.23)
    turn = dict(round_no=7, budget=budget, call_records=[], decision_elapsed_s=.4, repair_attempted=False,
                audit={"bash_audit": [replay]})
    totals, _ = cr.loop_costs(budget, [turn])
    assert totals["auto_decisions"] == totals["policy_replays"] == totals["tool_decisions"] == 1
    assert totals["model_decisions"] == totals["extra_calls"] == 0 and totals["bash_s"] == .23
    turn.update(call_records=[{"input_tokens": 5}], budget={**budget, "model_calls": 1, "input_tokens": 5})
    with pytest.raises(ValueError, match="charged"):
        cr.loop_costs(turn["budget"], [turn])
