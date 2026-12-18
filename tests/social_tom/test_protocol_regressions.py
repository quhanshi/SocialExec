"""Social-ToM protocol regression tests. No credentialed requests."""
import json
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.ct import ColoredTrailsAdapter
from socialrsi.agents.social_tom.workspace_c import SocialExecWorkspaceAgent, summarize_bash_audit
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
        partner_controller_factory=lambda e, cm: craft.CraftPartnerController(cm, e.model, e.effort, e.record_key))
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


def test_preview_has_real_ceiling_and_disables_screen_probe(monkeypatch):
    monkeypatch.setattr(suite, "load_prices", lambda root: {"test": (1., 2.)})
    args = SimpleNamespace(split="screen", limit=1, seats=["D1"], arms=["A"], model="test",
                           export_manifest=None, craft_cmd="preview")
    preview = craft.dispatch(args)
    assert preview["estimated_requests_heuristic"] == 64
    assert preview["estimated_upper_bound"]["requests"] >= 80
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
        assert "q_truth" not in str(messages) and "WSLS" not in str(messages)
        return response('{"q": 0.73, "b": null}')

    for arm in ("A", "T", "H"):
        task = SimpleNamespace(item_payload=sample, evaluated_seat="seeker", arm=arm,
                               model="test", effort="low", record_key=arm, manifest_entry=lambda: {})
        result = rhs_probes.evaluate_probe(task, model)
        assert result["predicted_q"] == 0.73 and result["b_truth"] == "N/A"
        assert result["brier_model"] == pytest.approx((0.73-result["actual_opp_choice"])**2)
    assert len(set(history)) == 1
    assert (tmp_path / "episodes.jsonl").read_bytes() == original
