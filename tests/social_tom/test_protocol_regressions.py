"""Social-ToM protocol regression tests. No credentialed requests."""
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.ct import ColoredTrailsAdapter
from socialrsi.adapters.benchmarks.hanabi.adapter import _is_critical_discard
from socialrsi.agents.social_tom.hypothetical_minds import HypothesisModule, HypothesisRecord
from socialrsi.agents.social_tom.methods import TurnBudgetMeter
from socialrsi.agents.social_tom.workspace_c import (
    SocialExecWorkspaceAgent, classify_bash_command, summarize_bash_audit, workspace_episode_metrics,
)
from socialrsi.analysis.loader import BatchValidationError
from socialrsi.analysis.social_tom_summary import _recompute_primary_from_trace, summarize_social_tom_run
from socialrsi.experiments import ct, craft, enact, hanabi, rhs, rhs_probes, social_tom_suite as suite
from socialrsi.workspace.shell_backend import ShellExecResult


def response(text, tools=None):
    return {"text": text, "usage": {"input_tokens": 18, "output_tokens": 8, "reasoning_tokens": 0}, "tool_calls": tools or [], "finish_reason": "stop"}


def test_no_implicit_oracle_move_and_no_judge_feedback():
    def invalid(*args, tag="", **kwargs):
        return response("NOT A MOVE" if "partner_Builder" in tag else "<message>hello</message>")

    args = SimpleNamespace(split="screen", seats=["D1"], arms=["A"], limit=1)
    ep = craft.plan(args, run_mode="offline_scripted")[0]
    record, trace = suite.play_social_tom_episode(
        episode=ep, adapter_factory=lambda _: craft.CraftAdapter(), call_model=invalid,
        partner_controller_factory=craft.CraftPartnerController)
    assert record["parse_failed"] and record["primary_score"] is None
    assert record["auxiliary_metrics"]["successful_moves"] == 0
    assert trace["partner_calls"][-1]["parse_error"]
    assert trace["events"][-2]["seat"] == "Builder"

    adapter = craft.CraftAdapter()
    for mute in (True, False):
        s = adapter.initialize({"item_id": ep.item_id, "other_roles": "muted_directors" if mute else "fixed_model_team"})
        while adapter.current_actor(s) != "Builder":
            actor = adapter.current_actor(s)
            adapter.execute_action(s, adapter.parse_action(s, actor, "<message>blue cue</message>")[0])
        assert ("blue cue" in str(adapter.render_turn_prompt(s, "Builder"))) is not mute
        move = adapter.seat_view(s, "Builder").extra_visible["oracle_moves"][0]
        adapter.execute_action(s, adapter.parse_action(s, "Builder", json.dumps(move))[0])
        assert "progress=" not in str(adapter.render_turn_prompt(s, "D1"))
        assert "progress=" not in str(adapter.shell_projection(s, "D1", 2))
        assert bool(s.turn_records[0]["delivered_messages"]) is not mute


def test_ct_allocation_and_no_stale_feedback():
    a = ColoredTrailsAdapter()
    s = a.initialize({"item_id": "ct_b00", "evaluated_seat": "P1", "other_roles": "ToM0"})
    a.advance_non_evaluated(s, None)
    actual = s.public_history[-1]["offer_for_actor"]

    def score(chips, cursor=0):
        return a.extract_observable_feedback(s, "P1", {
            "feedback_cursor": cursor, "predicted_fields": {
                "next_response_type": "propose", "expected_chips_kept_by_self": chips}}, None)

    assert score(actual)["match_score"] == 1
    assert score([0]*5)["match_score"] < 1
    assert score(None)["match_score"] == 0.5
    assert score(actual, a.feedback_cursor(s))["status"] == "unobservable"


def test_terminal_h_feedback_no_extra_decision_and_missing_trace(tmp_path):
    ct.smoke(SimpleNamespace(split="offline_dev", limit=1, seats=["P0"], arms=["A", "H"], run_dir=tmp_path))
    traces = list((tmp_path / "transcripts").glob("*.json"))
    h = next(t for t in (json.loads(p.read_text()) for p in traces) if t["arm_alias"] == "H")
    assert len(h["turns"]) == 1
    assert {u["match_score"] for u in h["terminal_feedback_updates"]} == {0., 1.}
    assert h["turns"][0]["audit"]["feedback_updates"] == []
    traces[0].unlink()
    with pytest.raises(BatchValidationError, match="recomputation mismatch"):
        summarize_social_tom_run(tmp_path)
    report = summarize_social_tom_run(tmp_path, strict=False)
    assert report["scorable"] == 1 and report["valid_paired_units"] == 0


def test_summary_resolves_run_under_configured_root(tmp_path, monkeypatch):
    run_id = "ct_paid_smoke"
    root = tmp_path / "runs"
    (tmp_path / run_id).mkdir()
    monkeypatch.chdir(tmp_path)
    ct.smoke(SimpleNamespace(split="smoke", limit=1, seats=["P0"], arms=["A"], run_dir=root / run_id))
    args = SimpleNamespace(ct_cmd="summary", run_id=run_id, runs_root=root, non_strict=False, out_dir=None)
    assert ct.dispatch(args)["scorable"] == 1
    path = root / run_id / "frozen_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    assert "suite_revision" not in manifest
    del manifest["tasks"][0]["smoke_probe_bash"]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(BatchValidationError, match="smoke_probe_bash"):
        ct.dispatch(args)


@pytest.mark.parametrize("bench,adapter,event", [
    ("hanabi", hanabi.HanabiAdapter(), {"kind": "hanabi_terminal", "life_exhausted": False, "team_score": 7}),
    ("enact", enact.EnactToMAdapter(), {"kind": "terminal_eval", "functional_goal_satisfied": True}),
    ("enact", enact.EnactToMAdapter(), {"kind": "enact_terminal", "functional_goal_satisfied": False}),
])
def test_missing_native_scoring_evidence_is_unscorable(bench, adapter, event):
    assert adapter.recompute_score_from_events([event], {})["primary_score"] is None
    assert _recompute_primary_from_trace({"benchmark": bench}, {"events": [event]}) is None


@pytest.mark.parametrize("predicted,index,expected", [
    (True, 1, True), ("true", 1, True), (" FALSE ", 1, False), ("false", 2, True),
    (False, 2, True), (None, 2, True), ("null", 2, True), ("yes", 1, None), (1, 1, None),
])
def test_hanabi_hint_feedback_updates_real_hypothesis(predicted, index, expected):
    state = SimpleNamespace(
        public_log=[{"player": "P1", "turn": 4, "action_type": "PLAY", "move": {"card_index": index}}],
        hint_events=[{"giver": "P0", "turn": 3, "targeted_indices": [1]}],
    )
    module = HypothesisModule()
    module.hypotheses = [HypothesisRecord("H1", "partner", "plays indicated slots")]
    module.pending_predictions = [{"hyp_id": "H1", "predicted_at_turn": 2, "predicted_fields": {
        "partner_next_action_type": "PLAY", "responded_to_hint": predicted,
    }}]
    updates, mismatch = module.evaluate_pending(adapter=hanabi.HanabiAdapter(), state=state, seat_name="P0", turn_idx=3)
    update, = updates
    assert update["matched"] is expected
    assert update["status"] == ("invalid_prediction" if expected is None else "observed")
    assert module.hypotheses[0].score == {True: 0.75, False: 0.25, None: 0.5}[expected]
    assert mismatch is (expected is False)


@pytest.mark.parametrize("rank,copies", list(enumerate([3, 2, 2, 2, 1])))
def test_hanabi_critical_only_on_last_unplayed_copy(rank, copies):
    card = {"color": "W", "rank": rank}
    for discarded in range(copies):
        pile = [card] * discarded + [{"color": "B", "rank": rank}]
        assert _is_critical_discard(card, {"W": 0}, pile) is (discarded == copies - 1)
        assert not _is_critical_discard(card, {"W": rank + 1}, pile)


@pytest.mark.parametrize("cmd,expected", [
    ('cd /work && python3 -c "chips=[1,0]; print(all(x>=0 for x in chips))"', "task_computation"),
    ("cd /work && python3 - <<'PY'\nprint(sum([1, 2]))\nPY", "task_computation"),
    ("cd /work && python3 - <<'PY' | head\nfor x in [1,2]: print(x)\nPY", "print_history_only"),
    ("cd /work && cat events.jsonl 2>/dev/null | head", "print_history_only"),
    ("cd /work && python3 -c 'print(\"a > b\")'", "print_history_only"),
    ("cd /work && echo result > private/out", "file_write_only"),
    ("cd /work && python3 -c 'print('", "unknown"),
    ("false || python3 prior.py", "unknown"),
])
def test_compound_bash_telemetry(cmd, expected):
    assert classify_bash_command(cmd) == expected


@pytest.mark.parametrize("cmd,path", [
    ("python -c 'import prior as p'", "prior.py"),
    ("python3 - <<'PY'\nfrom prior import best\nprint(best())\nPY", "prior.py"),
    ("cd /work && python - <<'PY'\nprint(1)\nPY\npython3 prior.py | tail", "prior.py"),
    ("python /tmp/prior.py", "/tmp/prior.py"),
    ("cd /tmp && python -m prior", "/tmp/prior.py"),
    ("python -c \"exec(open('/tmp/prior.py').read())\"", "/tmp/prior.py"),
    ("python - <<'PY'\nimport importlib.util\n"
     "s=importlib.util.spec_from_file_location('p','prior.py')\n"
     "m=importlib.util.module_from_spec(s)\nwith ctx:\n    s.loader.exec_module(m)\nPY", "prior.py"),
])
def test_prior_script_reuse_in_successful_calls(cmd, path):
    prior = {"prior.py", "/tmp/prior.py"}
    entry = {"command": cmd, "exit_code": 0}
    assert summarize_bash_audit([entry], prior_written_files=prior)["scripts_rerun"] == [path]
    for change in ({"exit_code": 1}, {"changed": {path: "new"}}, {"deleted": [path]}):
        assert not summarize_bash_audit([{**entry, **change}], prior_written_files=prior)["scripts_rerun"]


@pytest.mark.parametrize("cmd", [
    "python -c \"print(open('prior.py').read())\"",
    "python -c \"print('import prior')\"",
    "python -c 'import importlib.util as u; s=u.spec_from_file_location(\"p\",\"prior.py\")'",
    "cat > note.txt <<'EOF'\npython prior.py\nEOF",
    "python -c 'def never_called(): import prior'",
    "cd /tmp && python prior.py",
])
def test_mentions_do_not_count_as_reuse(cmd):
    entry = {"command": cmd, "exit_code": 0}
    assert not summarize_bash_audit([entry], prior_written_files={"prior.py"})["scripts_rerun"]


def test_whole_probe_turn_is_separate_from_autonomous_bash():
    first = [{"command": "cat task.md", "exit_code": 0},
             {"command": "cd /work && python3 -c 'print(3 > 2)'", "exit_code": 0},
             {"command": "echo 'print(42)' > a.py", "exit_code": 0, "changed": {"a.py": "hash"}}]
    second = [{"command": "cd /work && python3 a.py", "exit_code": 0}]
    turns = [{"audit": {"bash_audit": entries, "smoke_probe": probe, "post_exec_action_changed": probe,
                        "bash_summary": summarize_bash_audit(entries, prior_written_files=prior)}}
             for entries, probe, prior in [(first, True, set()), (second, False, {"a.py"})]]
    metrics = workspace_episode_metrics(turns)
    assert metrics["total_bash_calls"] == 4
    assert metrics["smoke_probe_bash_calls"] == 3 and metrics["bash_calls"] == 1
    assert metrics["c_smoke_probe_task_computation_calls"] == 1
    assert metrics["c_print_history_only_calls"] == metrics["c_task_computation_calls"] == 0
    assert metrics["c_cross_turn_script_reuse"]
    assert metrics["c_post_exec_comparable_turns"] == 1 and metrics["c_post_exec_action_changes"] == 0
    for t in turns:
        t["audit"]["bash_summary"] = {"bash_calls": 99}
    assert workspace_episode_metrics(turns, reclassify=True) == metrics


def test_telemetry_distinguishes_print_read_and_execution():
    def audit(cmd, status=0):
        return summarize_bash_audit([{"command": cmd, "stdout": "1", "exit_code": status}],
                                    prior_written_files={"prior.py"})

    for cmd in ("python -c 'print(1)'", "echo prior.py", "cat prior.py"):
        assert audit(cmd)["task_computation_calls"] == 0
        assert not audit(cmd)["cross_turn_script_reuse"]
        assert audit(cmd)["tool_status"] == "output_not_confirmed"
    assert audit("python3 -c 'print(sum([1, 2]))'")["task_computation_calls"] == 1
    assert audit("python3 prior.py")["cross_turn_script_reuse"]
    assert not audit("python3 prior.py", 1)["cross_turn_script_reuse"]


@pytest.mark.parametrize("initial,expected", [("", None), ('{"action":0}', True), ('{"action":1}', False)])
def test_compare_only_explicit_same_turn_proposal(initial, expected):
    class Backend:
        def run(self, command, files, *_):
            return ShellExecResult(command, "answer=1", "", 0, False, False, 0.1), files

    def model(m, system, messages, **kw):
        if any(msg.get("role") == "tool_results" for msg in messages):
            return response('{"action":1}')
        return response(initial, [{"name": "bash", "id": "t1", "input": {"command": "cat task.md"}}])

    agent = SocialExecWorkspaceAgent(episode_key="e", seat_name="seeker", model="test",
                                     call_model=model, backend=Backend())
    state = SimpleNamespace(history=[], round_no=1, evaluated_role="seeker", cumulative_payoff=0)
    res = agent.decide_turn(adapter=rhs.RepeatedHideSeekAdapter(), state=state, seat_name="seeker",
                            turn_idx=1, tag_prefix="episode")
    assert res.audit["bash_summary"]["tool_status"] == "output_delivered"
    assert res.audit["post_exec_action_changed"] is expected


def test_output_limit_frozen_for_seat_partner_and_repair(tmp_path, monkeypatch):
    from socialrsi import env

    monkeypatch.setattr(env, "DEFAULT_WORKSPACE_ROOT", tmp_path)
    config = tmp_path / "llm.toml"
    config.write_text("[default]\nmax_output_tokens = 12345\n", encoding="utf-8")
    args = SimpleNamespace(split="screen", seats=["D1"], arms=["A"], limit=1)
    episodes = craft.plan(args, run_mode="offline_scripted")
    config.write_text("[default]\nmax_output_tokens = 23456\n", encoding="utf-8")
    budget = craft.build_manifest(episodes)["budget"]
    assert budget["max_tokens_per_call"] == 12345
    assert budget["max_total_tokens_per_turn"] is None
    assert craft.plan(args)[0].budget_policy.max_tokens_per_call == 23456
    seen = {}

    def invalid(*args, tag, max_tokens, **kwargs):
        seen[tag] = max_tokens
        if "partner_Builder" in tag:
            return response("NOT A MOVE")
        return response("<message>hello</message>" if "partner_" in tag or tag.endswith("/repair") else "")

    suite.play_social_tom_episode(
        episode=episodes[0], adapter_factory=lambda _: craft.CraftAdapter(), call_model=invalid,
        partner_controller_factory=craft.CraftPartnerController)
    assert any("partner_" in tag for tag in seen)
    assert any(tag.endswith("/repair") for tag in seen)
    assert set(seen.values()) == {12345}


def test_no_turn_token_clipping_and_usage_still_counted():
    meter = TurnBudgetMeter()
    meter.record_response(stage="first", raw_resp={"usage": {"input_tokens": 54000, "output_tokens": 16384}})
    assert (meter.input_tokens, meter.output_tokens, meter.total_tokens) == (54000, 16384, 70384)
    assert meter.can_call_auxiliary()
    assert meter.next_max_tokens("prompt", [], reserve_tokens=3072) == 32768
    meter.model_calls = meter.policy.max_model_calls_per_turn
    assert meter.next_max_tokens("prompt", []) is None


def test_workspace_preserves_output_limit_after_large_tool_turn(monkeypatch):
    class Backend:
        def run(self, command, files, *_):
            return ShellExecResult(command, "answer=1", "", 0, False, False, 0.1), files

    limits = []

    def model(m, system, messages, **kw):
        limits.append(kw["max_tokens"])
        if len(limits) == 1:
            result = response("", [{"name": "bash", "id": "t1", "input": {"command": "cat task.md"}}])
            result["usage"]["input_tokens"] = 65000
            return result
        return response("invalid" if len(limits) == 2 else '{"action":1}')

    monkeypatch.setattr(suite, "load_max_output_tokens", lambda: 23456)
    ep = rhs.plan(SimpleNamespace(split="screen", limit=1, roles=["seeker"], arms=["C"]))[0]
    agent = SocialExecWorkspaceAgent(episode_key="e", seat_name="seeker", model="test",
                                     call_model=model, backend=Backend(), budget_policy=ep.budget_policy)
    state = SimpleNamespace(history=[], round_no=1, evaluated_role="seeker", cumulative_payoff=0)
    result = agent.decide_turn(adapter=rhs.RepeatedHideSeekAdapter(), state=state, seat_name="seeker",
                               turn_idx=1, tag_prefix="episode")
    assert result.repair_attempted and result.action is not None
    assert limits == [23456] * 3


def test_preview_has_real_ceiling_and_disables_screen_probe(monkeypatch):
    monkeypatch.setattr(suite, "load_max_output_tokens", lambda: 12345)
    monkeypatch.setattr(suite, "load_prices", lambda root: {"test": (1., 2.)})
    args = SimpleNamespace(split="screen", limit=1, seats=["D1"], arms=["A"], model="test",
                           export_manifest=None, craft_cmd="preview")
    preview = craft.dispatch(args)
    assert preview["estimated_requests_heuristic"] == 64
    assert preview["estimated_upper_bound"]["requests"] >= 80
    upper = preview["estimated_upper_bound"]
    assert upper["max_output_tokens_per_call"] == 12345
    assert upper["max_output_tokens_ceiling"] == upper["requests"] * 12345
    assert preview["estimated_upper_bound"]["estimated_output_cost_usd_ceiling"] > 0
    args.smoke_probe_bash = True
    with pytest.raises(ValueError, match="development smoke"):
        craft.plan(args)


def test_rhs_anchor_is_read_only_and_harness_probes_use_same_prefix(tmp_path):
    rhs.smoke(SimpleNamespace(split="offline_dev", limit=1, roles=["seeker"], arms=["A","T"], run_dir=tmp_path))
    original = (tmp_path / "episodes.jsonl").read_bytes()
    refs = rhs.run_offline_diagnostic_on_run(tmp_path)
    assert refs["probes_count"] == 3
    assert all(p["brier_model"] is None and p["predicted_q"] is None for p in refs["probes"])
    sample, = rhs_probes.fixed_prefixes(tmp_path, [5])
    assert len(sample["prefix"]) == 4
    assert "truth" not in str(sample["prefix"])
    history = []
    def model(m, system, messages, **kw):
        history.append(messages[0]["content"])
        assert kw["max_tokens"] == 13579
        assert "q_truth" not in str(messages) and "WSLS" not in str(messages)
        return response('{"q": 0.73, "b": null}')

    for arm in ("A", "T", "H"):
        task = SimpleNamespace(item_payload=sample, evaluated_seat="seeker", arm=arm,
                               budget_policy=replace(suite.SOCIAL_TOM_BUDGET_POLICY, max_tokens_per_call=13579),
                               model="test", effort="low", record_key=arm, manifest_entry=lambda: {})
        result = rhs_probes.evaluate_probe(task, model)
        assert result["predicted_q"] == 0.73 and result["b_truth"] == "N/A"
        assert result["brier_model"] == pytest.approx((0.73-result["actual_opp_choice"])**2)
    assert len(set(history)) == 1
    assert (tmp_path / "episodes.jsonl").read_bytes() == original
