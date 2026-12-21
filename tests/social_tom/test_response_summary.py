"""Offline S0/S1/S2 score comparisons and scheduled policy accounting."""
import csv
import hashlib
import json

import pytest

from socialrsi.agents.social_tom.methods import resolve_method_id
from socialrsi.agents.social_tom.policy import POLICY_RUN, install_command
from socialrsi.analysis.social_tom_summary import summarize_social_tom_run
from socialrsi.analysis.social_tom_work import audit_run
from socialrsi.analysis.loader import BatchValidationError, EpisodeConflictError


def _turn(*entries, probe=False):
    auto = any(e.get("policy_event") == "replay" and e["submission"] == "accepted" for e in entries)
    calls = [] if auto else [dict(input_tokens=10, output_tokens=5, reasoning_tokens=3)]
    return {"call_records": calls, "audit": {
        "bash_audit": entries, "bash_summary": {"bash_calls": 999},
        "smoke_probe": probe, "program_submitted": any(e.get("submission") == "accepted" for e in entries),
    }}


def _policy_entries():
    source, command = install_command({"python": "return {'action': c['round_no'] % 2}"})
    accepted = {"exit_code": 0, "submission": "accepted", "stdout": '{"action":1}'}
    install = dict(accepted, command=command, policy_event="install",
                   changed={"policy.py": hashlib.sha256(source).hexdigest()})
    replay = dict(accepted, command=POLICY_RUN, policy_event="replay")
    return install, replay


def _write_run(root, arms):
    tasks, rows = [], []
    for alias, (wins, turns) in arms.items():
        arm = resolve_method_id(alias)
        task = dict(record_key=alias, arm=arm, arm_alias=alias, pair_key="pair", cluster_key="seed",
                    benchmark="rhs", protocol_version="fixture", split="smoke", run_mode="offline_scripted",
                    smoke_probe_bash=turns[0]["audit"]["smoke_probe"], item_id="seed", evaluated_seat="seeker",
                    other_roles="fixture", env_seed=1, repeat=0, model="test", reasoning_effort="low",
                    opening_sha256="test")
        tasks.append(task)
        events = [dict(kind="rhs_round", round=i, seeker_action=i % 2,
                       hider_action=i % 2 if i <= wins else 1 - i % 2) for i in range(1, 51)]
        events.append(dict(kind="rhs_terminal", parse_failed=False, cumulative_payoff=2 * wins - 50))
        path = root / f"{alias}.json"
        path.write_text(json.dumps({**task, "turns": turns, "events": events}), encoding="utf-8")
        n = sum(len(t["call_records"]) for t in turns)
        rows.append({**task, "trace": path.name, "primary_score": 2 * wins - 50, "parse_failed": False,
                     "model_calls": n, "input_tokens": n * 10, "output_tokens": n * 5, "reasoning_tokens": n * 3,
                     "bash_calls": 999, "total_bash_calls": 999})
    manifest = dict(tasks=tasks, arms=[t["arm"] for t in tasks], keys=list(arms),
                    benchmark="rhs", run_mode="offline_scripted")
    (root / "frozen_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (root / "episodes.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")


def test_queue_wait_includes_policy_replays_and_preserves_missing_values(tmp_path):
    install, replay = _policy_entries()
    turns = [_turn(dict(install, docker_queue_wait_s=0.0)), _turn(dict(replay, docker_queue_wait_s=1.25))]
    turns += [_turn(replay)] * 48
    _write_run(tmp_path, {"S2": (25, turns), "S0": (25, [_turn()] * 50)})
    result = summarize_social_tom_run(tmp_path, out_dir=tmp_path / "summary")
    arm = result["arms"][resolve_method_id("S2")]
    assert arm["total_bash_calls"] == 50 and arm["docker_queue_measured_calls"] == 2
    assert arm["docker_queue_wait_s"] == 1.25
    assert result["arms"][resolve_method_id("S0")]["docker_queue_wait_s"] is None
    with (tmp_path / "summary/decision_audit.csv").open(encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["arm_alias"] == "S2"]
    assert [r["docker_queue_wait_s"] for r in rows[:3]] == ["0.0", "1.25", ""]
    assert [r["docker_queue_measured_calls"] for r in rows[:3]] == ["1", "1", "0"]


def test_response_text_pairs_with_baseline_and_each_workspace(tmp_path):
    direct = [_turn()] * 50
    _write_run(tmp_path, {"S2": (29, direct), "S0": (25, direct), "A": (24, direct),
                          "S1": (23, direct), "C1": (26, direct)})
    result = summarize_social_tom_run(tmp_path, out_dir=tmp_path / "summary")
    comparisons = result["paired_comparisons"]
    assert result["valid_paired_units"] == 1 and len(comparisons) == 10
    for lhs, rhs, diff in (("S0", "A", 2), ("C1", "S0", 2), ("S1", "S0", -4),
                           ("S2", "S0", 8), ("S2", "S1", 12)):
        comp = comparisons[f"{resolve_method_id(lhs)}_vs_{resolve_method_id(rhs)}"]
        assert comp["pairs"] == 1 and comp["mean_diff"] == diff
        assert comp["planned_pairs"] == 1 and comp["lhs_only"] == comp["rhs_only"] == 0
        assert comp["lhs_input_tokens"] == 500 and comp["rhs_output_tokens"] == 250
        assert comp["weighted_ratio_4"] == comp["weighted_ratio_5"] == 1
    assert result["scoring_exclusions"] == []
    assert all(data["model_calls"] == 50 and data["input_tokens"] == 500 and
               data["output_tokens"] == 250 for data in result["arms"].values())


@pytest.mark.parametrize("field", ["env_seed", "opening_sha256", "other_roles", "reasoning_effort"])
def test_manifest_requires_shared_conditions_even_when_results_are_pending(tmp_path, field):
    direct = [_turn()] * 50
    _write_run(tmp_path, {"S1": (25, direct), "S0": (25, direct)})
    (tmp_path / "episodes.jsonl").write_text("", encoding="utf-8")
    path = tmp_path / "frozen_manifest.json"
    manifest = json.loads(path.read_text("utf-8"))
    manifest["tasks"][1][field] = "changed"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(BatchValidationError, match=field):
        summarize_social_tom_run(tmp_path, strict=False)


def test_diagnostic_rejects_duplicate_results_and_missing_planned_arms(tmp_path):
    _write_run(tmp_path, {"S1": (25, [_turn()] * 50)})
    path = tmp_path / "episodes.jsonl"
    row = path.read_text("utf-8")
    path.write_text(f"{row}\n{row}", encoding="utf-8")
    with pytest.raises(EpisodeConflictError):
        summarize_social_tom_run(tmp_path, strict=False)
    path.write_text(row, encoding="utf-8")
    path = tmp_path / "frozen_manifest.json"
    manifest = json.loads(path.read_text("utf-8"))
    manifest["arms"].append(resolve_method_id("S0"))
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(BatchValidationError, match="Incomplete pair"):
        summarize_social_tom_run(tmp_path)


def test_missing_opposite_rhs_actions_cannot_cancel_out(tmp_path):
    _write_run(tmp_path, {"S1": (25, [_turn()] * 50)})
    path = tmp_path / "S1.json"
    trace = json.loads(path.read_text("utf-8"))
    for idx in (0, 25):
        trace["events"][idx]["seeker_action"] = None
    path.write_text(json.dumps(trace), encoding="utf-8")
    assert summarize_social_tom_run(tmp_path, strict=False)["scorable"] == 0


def test_complete_profiles_and_unresolved_retries_keep_one_episode_per_key(tmp_path):
    direct = [_turn()] * 50
    _write_run(tmp_path, {"S1": (29, direct), "S0": (25, direct)})
    path = tmp_path / "episodes.jsonl"
    first, second = path.read_text("utf-8").splitlines()
    errors = [json.dumps({"record_key": "S0", "error": x}) for x in ("first", "second")]
    path.write_text("\n".join([first, *errors]), encoding="utf-8")
    out = tmp_path / "audit"
    before = summarize_social_tom_run(tmp_path, out_dir=out)
    assert before["failed_episode_attempts"] == 2
    assert before["episode_error_rows"] == 2 and before["logged_failed_worker_attempts"] is None
    exc, = before["scoring_exclusions"]
    assert exc["reason"] == "unresolved_error" and exc["record_key"] == "S0"
    contrast, = before["paired_comparisons"].values()
    assert contrast["lhs_only"] == 1 and contrast["pairs"] == 0
    assert contrast["weighted_ratio_4"] is None and contrast["lhs_output_tokens"] is None
    assert (out / "scoring_exclusions.csv").is_file()
    (tmp_path / "attempt_errors.jsonl").write_text('{"record_key":"S0","attempt":1}\n', encoding="utf-8")
    assert summarize_social_tom_run(tmp_path)["logged_failed_worker_attempts"] == 1
    assert before["unresolved_errors"] == [dict(record_key="S0", error="second", attempts=2)]
    assert before["arms"][resolve_method_id("S0")]["technical_failures"] == 1
    assert all(p["pairs"] == 0 and p["mean_input_tokens"] is None for p in before["matched_profiles"])
    with (out / "episodes.csv").open(encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == 2
    path.write_text("\n".join([first, *errors, second]), encoding="utf-8")
    after = summarize_social_tom_run(tmp_path, out_dir=out)
    assert after["unresolved_errors"] == [] and after["failed_episode_attempts"] == 2
    overall = [p for p in after["matched_profiles"] if p["scope"] == "overall"]
    assert sorted(p["mean_primary_score"] for p in overall) == [0, 8]
    assert all(p["planned"] == p["pairs"] == 1 and p["mean_output_tokens"] == 250 for p in overall)
    with (out / "matched_profiles.csv").open(encoding="utf-8") as f:
        assert [r["other_roles"] for r in csv.DictReader(f)] == ["", "", "fixture", "fixture"]


def test_hanabi_terminal_cannot_silently_erase_points():
    from socialrsi.analysis.social_tom_summary import _check_hanabi_moves

    move = dict(kind="hanabi_move", turn=1, move={"action_type": "PLAY"},
                life_lost=False, life_tokens=3, fireworks={"B": 1})
    terminal = dict(kind="hanabi_terminal", fireworks={"B": 1}, life_exhausted=False)
    _check_hanabi_moves([move, terminal])
    with pytest.raises(ValueError, match="nonterminal"):
        _check_hanabi_moves([move, dict(terminal, end_of_game_status="NOT_FINISHED")])
    with pytest.raises(ValueError, match="premature"):
        _check_hanabi_moves([dict(move, deck_size=40), dict(terminal, deck_size=40)])
    with pytest.raises(ValueError, match="deck"):
        _check_hanabi_moves([dict(move, deck_size=1), dict(terminal, deck_size=0)])
    with pytest.raises(ValueError, match="terminal"):
        _check_hanabi_moves([move, dict(terminal, life_exhausted=True)])
    with pytest.raises(ValueError, match="counters"):
        _check_hanabi_moves([dict(move, life_tokens=2), terminal])


def test_forecast_pairs_and_private_counts(tmp_path):
    direct = [_turn() for _ in range(50)]
    forecast = [_turn() for _ in range(50)]
    forecast[0]["audit"]["forecast_out"] = "private note"
    forecast[1]["audit"]["forecast_in"] = "private note"
    forecast[-1]["audit"]["forecast_out"] = "no next turn"
    _write_run(tmp_path, {"S6": (29, forecast), "S0": (25, direct), "S4": (26, direct), "S5": (27, forecast)})
    out = tmp_path / "summary"
    result = summarize_social_tom_run(tmp_path, out_dir=out)
    assert len(result["paired_comparisons"]) == 6
    assert result["forecast_contrast"] == {
        "units": 1, "clusters": 1,
        "mean_differences": {"S5-S0": 4, "S6-S4": 6, "S4-S0": 2, "S6-S5": 4, "(S6-S4)-(S5-S0)": 2},
    }
    for alias in ("S5", "S6"):
        stats = result["arms"][resolve_method_id(alias)]
        assert stats["forecast_written"] == 2 and stats["forecast_opportunities"] == 1
        assert stats["forecast_received"] == 1 and stats["forecast_mismatches"] == 0
    assert "private note" not in (out / "decision_audit.csv").read_text(encoding="utf-8")


def test_forecast_interaction_does_not_compare_different_units():
    from socialrsi.analysis.social_tom_summary import _forecast_contrast, _forecast_counts
    arms = [resolve_method_id(a) for a in ("S0","S4","S5","S6")]
    rows = {(str(i % 2),arm): {"primary_score":i} for i,arm in enumerate(arms)}
    result = _forecast_contrast(set(arms), ["0","1"], rows)
    assert result["units"] == 0 and all(v is None for v in result["mean_differences"].values())
    assert _forecast_counts({"forecast_out":"x"}, {}, True)["forecast_expired_auto"] == 1
    assert _forecast_counts({"forecast_out":"x"}, {"forecast_in":"x"}, True)["forecast_mismatches"] == 1


def test_unified_checks_and_skipped_reads_are_separate_from_voluntary_bash(tmp_path):
    source = b"from w import c\nprint(c['round'])\n"
    digest = hashlib.sha256(source).hexdigest()
    install = dict(command="cat >auto.py <<'PY'\n" + source.decode() + "PY", exit_code=0,
                   changed={"auto.py": digest, ".notes.json": "test"}, armed_sha256=digest)
    replay = dict(command="python auto.py", scheduled_check=True, armed_sha256=digest, exit_code=0,
                  result_delivered=True, stdout="x"*1800, preview_clipped=False)
    failure = dict(command="python auto.py", scheduled_check=True, exit_code=1)
    turns = [_turn(install)] + [_turn(replay)] * 48 + [_turn(failure)]
    turns[0]["audit"]["bash_summary"]["repeated_reads_skipped"] = 1
    _write_run(tmp_path, {"SocialExec": (25, turns)})
    result = summarize_social_tom_run(tmp_path, out_dir=tmp_path / "summary")
    independent, = audit_run(tmp_path)["arms"]
    arm = result["arms"]["socialexec"]
    assert arm["total_bash_calls"] == 50 and arm["policy_auto_accepted"] == 0
    assert independent["note_write_calls"] == 1 and independent["note_available_turns"] == 49
    for key, value in dict(bash_calls=1, scheduled_checks=49, check_evidence_delivered=48, check_pauses=1,
                           repeated_reads_skipped=1, script_reuse_turns=0, program_submissions=0).items():
        assert arm[key] == independent[key] == value
    with (tmp_path / "summary/decision_audit.csv").open(encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert rows[1]["bash_calls"] == rows[1]["over_preview_limit"] == "0"
    assert rows[1]["scheduled_checks"] == rows[1]["total_bash_calls"] == "1"


def test_policy_replay_separate_from_model_commands_and_reuse(tmp_path):
    install, replay = _policy_entries()
    abstain = dict(replay, submission="abstain", stdout="null")
    failed = dict(replay, submission="rejected", stdout="", exit_code=1)
    manual = dict(command=POLICY_RUN, exit_code=0, stdout='{"action":0}')
    turns = [_turn(install), _turn(replay), _turn(abstain, manual), _turn(failed, install)] + [_turn(replay)] * 46
    _write_run(tmp_path, {"S2": (25, turns)})
    result = summarize_social_tom_run(tmp_path, out_dir=tmp_path / "summary")
    arm = result["arms"]["socialexec_policy"]
    assert arm["model_calls"] == arm["voluntary_turns"] == arm["bash_calls"] == 3
    assert (arm["input_tokens"], arm["output_tokens"], arm["reasoning_tokens"]) == (30, 15, 9)
    assert arm["script_reuse_turns"] == 1
    assert arm["policy_replay_attempts"] == 49 and arm["total_bash_calls"] == 52
    assert arm["policy_replay_script_reuse_turns"] == 48
    assert arm["policy_replay_abstentions"] == arm["policy_auto_failures"] == 1
    assert arm["policy_auto_computed"] == arm["policy_auto_accepted"] == 47
    assert arm["program_submissions"] == arm["policy_install_accepted"] == 2
    assert arm["total_program_submissions"] == 49 and arm["total_program_rejections"] == 1
    assert not arm["program_rejections"]
    behavior = result["workspace_behavior_by_arm"]["socialexec_policy"]
    assert behavior["bash_calls"] == 3 and behavior["total_bash_calls"] == 52
    independent, = audit_run(tmp_path)["arms"]
    for key in ("model_calls", "bash_calls", "program_submissions", "script_reuse_turns",
                "policy_auto_computed", "policy_auto_accepted", "policy_replay_attempts"):
        assert arm[key] == independent[key]
    with (tmp_path / "summary/decision_audit.csv").open(encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert rows[1]["policy_auto_action_origin"] == "computed"
    assert rows[1]["program_submitted"] == rows[1]["script_reused"] == "False"
    assert rows[2]["script_reused"] == "True" and rows[2]["total_bash_calls"] == "2"
    assert rows[3]["policy_auto_failures"] == rows[3]["policy_install_accepted"] == "1"


def test_probe_and_automatic_turns_preserve_totals_without_voluntary_reuse(tmp_path):
    install, replay = _policy_entries()
    _write_run(tmp_path, {"S2": (49, [_turn(install, probe=True)] + [_turn(replay)] * 49)})
    result = summarize_social_tom_run(tmp_path, out_dir=tmp_path / "summary")
    with (tmp_path / "summary/arm_summary.csv").open(encoding="utf-8") as stream:
        arm, = csv.DictReader(stream)
    assert arm["model_calls"] == arm["smoke_probe_bash_calls"] == "1"
    assert arm["bash_calls"] == arm["script_reuse_turns"] == arm["voluntary_turns"] == "0"
    assert arm["total_bash_calls"] == arm["total_program_submissions"] == "50"
    assert arm["policy_auto_accepted"] == arm["policy_replay_script_reuse_turns"] == "49"
    assert not result["workspace_behavior_by_arm"]["socialexec_policy"]["cross_turn_script_reuse_episodes"]


def test_role_and_arm_tables_include_failed_attempts_without_inventing_zero_prices(tmp_path):
    _write_run(tmp_path, {"A": (25, [_turn()] * 50), "S0": (24, [_turn()] * 50)})
    success = dict(status_code=200, ok=True, usage={"input_tokens": 10, "output_tokens": 5},
                   cost_origin="provider_reported", cost_usd=0.0, latency_s=1)
    rows = [dict(record_key="A", role="seat", status_code=200, ok=False, usage=None, latency_s=2)]
    rows.extend(dict(success, record_key="A", role="seat", cost_usd=0.01) for _ in range(50))
    rows.extend(dict(success, record_key="S0", role="other") for _ in range(50))
    (tmp_path / "requests.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")
    out = tmp_path / "summary"
    summary = summarize_social_tom_run(tmp_path, out_dir=out)
    assert summary["usage_journal"]["failed_requests"] == 1
    assert summary["usage_journal"]["cost_usd"] is None
    with (out / "usage_summary.csv").open(encoding="utf-8") as f:
        roles = {r["role"]: r for r in csv.DictReader(f)}
    seat = roles["seat"]
    assert seat["failed_requests"] == seat["failed_unknown_usage"] == seat["accepted_unknown_usage"] == "1"
    assert seat["cost_usd"] == "" and round(float(seat["accounted_usd"]), 4) == 0.5
    assert roles["other"]["cost_usd"] == "0.0"
    with (out / "arm_summary.csv").open(encoding="utf-8") as f:
        arms = {r["arm_alias"]: r for r in csv.DictReader(f)}
    a = arms["A"]
    assert (a["journal_requests"], a["model_calls"], a["journal_failed_requests"]) == ("51", "50", "1")
    assert a["journal_accepted_failed_unknown_usage"] == "1" and a["cost_usd"] == ""
    assert a["journal_input_tokens"] == a["input_tokens"] == "500"
    assert float(a["journal_sum_request_latency_s"]) == 52
    assert arms["S0"]["cost_usd"] == "0.0"
    with (out / "episode_usage.csv").open(encoding="utf-8") as f:
        episodes = {r["record_key"]:r for r in csv.DictReader(f)}
    assert episodes["A"]["status"] == episodes["S0"]["status"] == "matched"
    assert episodes["A"]["journal_requests"] == "51"
    assert episodes["A"]["journal_minus_episode_output_tokens"] == ""
    assert episodes["S0"]["journal_minus_episode_input_tokens"] == "0"
    assert "by_record" not in summary["usage_journal"]


def test_episode_usage_keeps_paid_incomplete_and_unmapped_requests(tmp_path):
    direct = [_turn()] * 50
    _write_run(tmp_path, {"A": (27, direct), "S0": (26, direct)})
    path = tmp_path / "episodes.jsonl"
    only = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert only["record_key"] == "A"
    only.update(resumed_decisions=2, resumed_model_calls=2, resumed_input_tokens=20, resumed_output_tokens=10)
    path.write_text(json.dumps(only) + "\n", encoding="utf-8")
    receipts = [dict(record_key=k, ok=True, role="seat", usage=dict(input_tokens=10, output_tokens=5))
                for k in ["A"] * 51 + ["S0"] * 2 + ["unplanned"]]
    (tmp_path / "requests.jsonl").write_text("\n".join(map(json.dumps, receipts)) + "\n", encoding="utf-8")
    out = tmp_path / "summary"
    summary = summarize_social_tom_run(tmp_path, out_dir=out)
    with (out / "episode_usage.csv").open(encoding="utf-8") as f:
        rows = {r["record_key"]:r for r in csv.DictReader(f)}
    assert rows["A"]["status"] == "valid_unmatched"
    assert rows["A"]["resumed_decisions"] == "2"
    assert rows["A"]["journal_minus_episode_input_tokens"] == "10"
    assert rows["A"]["journal_minus_episode_output_tokens"] == "5"
    assert rows["S0"]["status"] == "unfinished" and rows["S0"]["input_tokens"] == ""
    assert rows["unplanned"]["status"] == "unmapped" and rows["unplanned"]["journal_requests"] == "1"
    assert sum(int(r["journal_requests"]) for r in rows.values()) == summary["usage_journal"]["requests"] == 54
    with (out / "arm_summary.csv").open(encoding="utf-8") as f:
        a = next(r for r in csv.DictReader(f) if r["arm_alias"] == "A")
    assert a["resumed_episodes"] == "1" and a["resumed_input_tokens"] == "20"


def test_summary_sees_preflight_only_rejections_and_trial_only_commands(tmp_path):
    # Detect these from receipts even in an archived manifest with no new policy events.
    rejected = _turn()
    rejected["audit"]["policy_rejections"] = ["invalid_source", "workspace_rejected", "requires_single_call"]
    command = ("python - <<'PY'\nfrom w.trials import c, moves, trials\n"
               "print(sum(b['choice']==r[0]['action'] for b,r in trials))\nPY")
    trial = _turn(dict(command=command, round=2, exit_code=0, input_sha256={"trials.json": "digest"}))
    _write_run(tmp_path, {
        "S1": (25, [_turn(), trial, _turn(*trial["audit"]["bash_audit"], probe=True)] + [_turn()] * 47),
        "S2": (25, [rejected] + [_turn()] * 49),
    })
    summary = summarize_social_tom_run(tmp_path, out_dir=tmp_path / "summary")
    plain, policy = (summary["arms"][resolve_method_id(alias)] for alias in ("S1", "S2"))
    assert policy["policy_rejections"] == 3
    assert policy["policy_install_attempts"] == policy["policy_auto_failures"] == policy["program_rejections"] == 0
    assert plain["trials_import_calls"] == plain["trials_use_calls"] == plain["trials_pair_comparison_calls"] == 1
    stats = summary["workspace_behavior_by_arm"][resolve_method_id("S1")]
    assert stats["trials_comparison_calls"] == 1
    by_arm = {row["arm_alias"]: row for row in audit_run(tmp_path)["arms"]}
    assert by_arm["S1"]["trials_use_calls"] == by_arm["S2"]["policy_invalid_source_rejections"] == 1
    with (tmp_path / "summary/arm_summary.csv").open(encoding="utf-8") as stream:
        rows = {r["arm_alias"]: r for r in csv.DictReader(stream)}
    assert rows["S1"]["trials_pair_comparison_calls"] == "1" and rows["S2"]["policy_rejections"] == "3"


def test_summary_reports_advice_without_inflating_submission_or_voluntary_counts(tmp_path):
    source = ("import json\nfrom w.trials import c, moves, trials\n\n"
              "def choose(c):\n    return str(sum(b['x'] == r[-1]['x'] for b,r in trials))\n\n"
              "print(json.dumps(choose(c), allow_nan=False))\n")
    args = dict(exit_code=0, submission="abstain", policy_advice=True, stdout='"observation"', result_delivered=True)
    install = dict(command=f"cat > policy.py <<'PY'\n{source}PY\npython policy.py", policy_event="install",
                   round=1, changed={"policy.py": hashlib.sha256(source.encode()).hexdigest()}, **args)
    replay = dict(command="python policy.py", policy_event="replay", round=2, **args)
    turns = [_turn(install), _turn(replay), _turn(dict(replay, result_delivered=False))] + [_turn()] * 47
    _write_run(tmp_path, {"S2": (25, turns)})
    summary = summarize_social_tom_run(tmp_path, out_dir=tmp_path / "summary")
    arm = summary["arms"][resolve_method_id("S2")]
    assert arm["policy_advice"] == arm["policy_abstentions"] == 3
    assert arm["policy_advice_delivered"] == arm["policy_replay_trials_comparison_calls"] == 2
    assert arm["policy_replay_advice_delivered"] == arm["policy_install_advice"] == 1
    assert arm["policy_auto_accepted"] == arm["total_program_submissions"] == arm["trials_use_calls"] == 0
    assert arm["voluntary_turns"] == arm["model_calls"] == 50
    assert arm["bash_calls"] == arm["trials_import_calls"] == arm["trials_empty_calls"] == 1
    with (tmp_path / "summary/decision_audit.csv").open(encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert rows[1]["policy_replay_advice"] == rows[1]["policy_replay_trials_pair_comparison_calls"] == "1"
    assert rows[1]["bash_calls"] == rows[1]["trials_import_calls"] == "0"
