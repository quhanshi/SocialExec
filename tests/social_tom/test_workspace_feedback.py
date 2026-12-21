"""Current-seat forecast lifecycle, intervention boundaries, and stable receipt compression."""
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.rhs import RepeatedHideSeekAdapter
from socialrsi.agents.social_tom import build_social_tom_agent
from socialrsi.experiments import ct, hanabi, rhs, social_tom_suite
from socialrsi.workspace import feedback, unified
from socialrsi.workspace.paths import digest
from socialrsi.workspace.shell_backend import ShellExecResult


class ForecastGuest:
    def run(self, command, files, inputs, library):
        assert feedback.MARKER not in files
        assert b"def predict(" in library["w/__init__.py"]
        n = json.loads(inputs["context.json"])["round"]
        if command in ("install", "revise", "save"):
            files["auto.py"] = ("# " + command).encode()
        if command == "stop":
            files.pop("auto.py")
        if command in ("install", "revise", "python auto.py"):
            files[feedback.MARKER] = json.dumps(dict(round=n, version=digest(files["auto.py"]),
                                                      value=int(files["auto.py"] == b"# install"))).encode()
        return ShellExecResult(command, "recommendation 1", "", 0, False, False, .01), files


def player(method, steps):
    messages = []
    responses = iter(steps)

    def model(name, system, history, **kwargs):
        messages.append(history[0]["content"])
        cmd = next(responses)
        return dict(text="" if cmd else '{"action":0}', usage={"input_tokens": 8, "output_tokens": 2},
                    finish_reason="tool_calls" if cmd else "stop",
                    tool_calls=[dict(id=str(len(messages)), name="bash", input={"command": cmd})] if cmd else [])

    agent = build_social_tom_agent(method_id=method, benchmark="rhs", episode_key="fixture", seat_name="seeker",
                                   call_model=model, model="deepseek-test")
    agent.workspace.backend = ForecastGuest()
    return agent, messages


def turn(agent, n, **kwargs):
    state = SimpleNamespace(round_no=n, evaluated_role="seeker", cumulative_payoff=n-1, opponent_name="secret",
                            history=[dict(round=i, eval_choice=0, opp_choice=0, eval_payoff=1, q_truth="secret")
                                     for i in range(1, n)])
    return agent.decide_turn(adapter=RepeatedHideSeekAdapter(), state=state, seat_name="seeker",
                             turn_idx=n, tag_prefix="test", **kwargs)


@pytest.mark.parametrize("intent,mode,command,shown", [
    ("edit", "reminder", None, True), ("edit", "neutral", None, True),
    ("disable", "reminder", None, True), ("edit", "off", None, False),
    ("keep", "reminder", None, False), ("undecided", "reminder", None, False),
    ("edit", "reminder", "revise", False), ("disable", "reminder", "stop", False),
])
def test_one_maintenance_check_on_pending_draft(intent, mode, command, shown):
    steps = ["install", None] + ([command] if command else []) + [None, None, None]
    agent, _ = player("SocialExecV3", steps)
    turn(agent, 1)
    sent = []
    model = agent.call_model
    def capture(name, system, history, **kw):
        sent.append(history)
        return model(name, system, history, **kw)
    agent.call_model = capture
    decision = turn(agent, 2, maintenance_plan=intent, maintenance_review=mode)
    audit = decision.audit["maintenance"]
    assert audit["shown"] is shown and ("draft" in audit) == shown
    assert decision.budget["model_calls"] == 1 + bool(command) + shown
    assert decision.budget["tool_calls"] == 1 + bool(command)
    assert decision.action.payload["action"] == 0
    if shown:
        assert sent[1][-2] == {"role": "assistant", "content": '{"action":0}'}
        assert (f"planned to {intent}" in sent[1][-1]["content"]) == (mode == "reminder")
    assert "maintenance" not in turn(agent, 3).audit


def test_review_can_change_file_and_register_only_final_prediction():
    agent, _ = player("SocialExecV3", ["install", None, None, "revise", None, None])
    turn(agent, 1)
    res = turn(agent, 2, maintenance_plan="edit")
    assert res.audit["maintenance"]["shown"] and res.audit["forecast"]["value"] == 0
    assert res.budget["model_calls"] == 3 and res.budget["input_tokens"] == 24
    assert res.budget["tool_calls"] == 2 and not res.audit["bash_audit"][0].get("forecast_committed")
    assert turn(agent, 3).audit["forecast_feedback"]["hit"]


def test_review_preserves_draft_when_only_closing_call_remains():
    agent, _ = player("SocialExecV3", ["install", None, None])
    turn(agent, 1)
    agent.budget_policy = replace(agent.budget_policy, max_model_calls_per_turn=2)
    res = turn(agent, 2, maintenance_plan="edit")
    assert not res.audit["maintenance"]["shown"] and res.budget["model_calls"] == 1
    assert res.action.payload["action"] == 0


@pytest.mark.parametrize("arm,show", [("SocialExecV2", True), ("SocialExec+Compact", False),
                                      ("SocialExec+Feedback", True), ("SocialExecV2+Domain", True)])
def test_only_revealed_predictions_count_and_versions_do_not_mix(arm, show):
    agent, messages = player(arm, ["install", None, None, "revise", None, None])
    a, b, c, d = [turn(agent, i).audit for i in range(1, 5)]
    assert not a["forecast_feedback"] and "Last resolved" not in messages[0]
    assert b["forecast_feedback"]["consecutive_misses"] == 1
    assert b["forecast_feedback"]["payoff"] == 1  # Action succeeded despite a wrong forecast.
    assert ("predicted=1 observed=0" in messages[2]) == show
    assert c["forecast_feedback"]["consecutive_misses"] == 2
    assert not c["bash_audit"][0].get("forecast_committed")
    assert c["forecast"]["value"] == 0 and c["forecast"]["version"] != a["forecast"]["version"]
    assert d["forecast_feedback"]["correct"] == d["forecast_feedback"]["resolved"] == 1
    assert d["forecast_feedback"]["consecutive_misses"] == 0
    assert "secret" not in str(messages) and feedback.MARKER not in agent.workspace.files


@pytest.mark.parametrize("cmd", ["stop", "save"])
def test_edit_without_forecast_or_removal_revokes_earlier_run(cmd):
    agent, _ = player("SocialExecV2", ["install", cmd, None, None])
    assert turn(agent, 1).audit["forecast"] is None
    assert not turn(agent, 2).audit["forecast_feedback"]


@pytest.mark.parametrize("item", [b"{", b"[]" * 400, b"null", b'{"value":0}', None])
def test_malformed_markers_do_not_create_scores(item):
    e = {}
    feedback.register(item, e, {}, "rhs", 0)
    assert "forecast" not in e


def test_unrevealed_invalid_cross_seat_and_stale_forecasts():
    files = {"auto.py": b"v1"}
    good = dict(version=digest(b"v1"), value=1, round=1)
    e = dict(seat="seeker", round=1, exit_code=0, warning="", truncated=False, timed_out=False,
             result_delivered=False, changed={}, deleted=[])
    for invalid in (dict(value=True), dict(round=2), dict(version=digest(b"v2")), dict(value=2)):
        feedback.register(json.dumps(good | invalid).encode(), e, files, "rhs", 0)
        assert "forecast" not in e
    feedback.register(json.dumps(good).encode(), e, files, "rhs", 0)
    assert feedback.commit([e], files) is None
    e["result_delivered"] = True
    assert feedback.commit([e], files)
    assert not feedback.summarize([e], files, "rhs", [], "seeker")
    moves = [dict(my_choice=0, opponent_choice=0, my_payoff=1)]
    assert not feedback.summarize([e], files, "rhs", moves, "hider")
    assert not feedback.summarize([e], files, "ct", moves, "seeker")
    restored = json.loads(json.dumps([e, e]))
    assert feedback.summarize(restored, files, "rhs", moves, "seeker")["resolved"] == 1


@pytest.mark.parametrize("bench,reply,value", [("ct", {"action": "propose"}, "propose"),
                                                ("hanabi", {"move": {"action_type": "DISCARD"}}, "DISCARD")])
def test_alternating_turns_wait_for_partner(bench, reply, value):
    history = [{"player": "P1", **reply}, {"player": "P0"}]
    assert feedback.revealed(bench, history, 1, "P0") is None
    assert feedback.revealed(bench, history + [{"player": "P1", **reply}], 1, "P0") == value
    assert feedback.revealed(bench, history, 0, "P0") is None


@pytest.mark.parametrize("experiment", [ct, hanabi, rhs])
def test_freezes_version_switches(experiment, monkeypatch):
    monkeypatch.setattr(social_tom_suite, "_docker_image_id", lambda _: "offline")
    monkeypatch.setattr(hanabi, "hle_image_id", lambda _: "offline")
    args = SimpleNamespace(split="smoke", limit=1, roles=["seeker"], seats=["P0"],
                           opponents=["WSLS" if experiment is rhs else "ToM0"], partners=["hle_simple"],
                           arms=["SocialExec", "SocialExecV2", "SocialExecV2+Domain", "SocialExec+Compact",
                                 "SocialExecV3", "SocialExecV3+Domain"])
    m = experiment.build_manifest(experiment.plan(args))
    assert "src/socialrsi/workspace/feedback.py" in m["hashes"]
    w = m["shell_workspaces"]
    assert w["socialexec"]["protocol"] == "socialexec_workspace_v1"
    assert w["socialexec_v2"]["show_feedback"] and not w["socialexec_v2_compact"]["show_feedback"]
    assert w["socialexec_v2"]["library_sha256"] == w["socialexec_v2_compact"]["library_sha256"]
    assert w["socialexec_v2"]["library_sha256"] != w["socialexec"]["library_sha256"]
    assert w["socialexec_v3"]["protocol"] == "socialexec_workspace_v3"
    assert w["socialexec_v3"]["compare_forecasts"]
    assert w["socialexec_v3"]["library_sha256"] != w["socialexec_v2"]["library_sha256"]
    assert m["domain_tools"]["arms"] == ["socialexec_v2_domain","socialexec_v3_domain"]


def test_compression_keeps_errors_scheduled_checks_and_latest_command():
    e = dict(exit_code=0, warning="", truncated=False, timed_out=False, stdout="a"*1900+"tail", stderr="")
    assert len(unified.receipt(e, "", compact=True)) <= 900 and e["preview_clipped"]
    for change in (dict(scheduled_check=True), dict(stderr="bad"), dict(exit_code=1)):
        assert unified.receipt(e | change, "", compact=True) == unified.receipt(e | change, "")
    record = dict(name="bash", args={"command": "x"*1200}, output="evidence")
    earlier, final = unified.compact_closing([record, record])
    assert len(earlier["args"]["command"]) < 320 and earlier["output"] == final["output"]
    assert len(final["args"]["command"]) == 1200


def test_v3_first_miss_without_comparison_triggers_review_once():
    agent, messages = player("SocialExecV3", ["install", None, "stop", None, None])
    one,two,three = [turn(agent,i).audit for i in (1,2,3)]
    assert not one["review_due"] and two["review_due"] and not three["review_due"]
    assert "Before deciding, check" in messages[2] and "Before deciding, check" not in messages[-1]
    assert not feedback.needs_review(two["forecast_feedback"], 3)
    assert not feedback.needs_review(two["forecast_feedback"] | {"active_version":False}, 2)


@pytest.mark.parametrize("bad", [
    {}, {"x": {"value": True}}, {"x": {"value": 1,"past":[1]}},
    {"x": {"value": 0,"past":[False,1]}}, {"evil\n": {"value": 0}},
    {str(i): {"value":0} for i in range(5)},
])
def test_v3_invalid_candidate_does_not_resurrect_previous_forecast(bad):
    files = {"auto.py":b"program"}
    e = dict(round=3, seat="s", exit_code=0, warning="", timed_out=False, truncated=False,
             changed={}, deleted=[], result_delivered=True)
    raw = dict(value=1, round=3, version=digest(files["auto.py"]))
    trials = json.dumps(dict(views=[[{},0],[{},1]], moves=[{"opponent_choice":0}]*2))
    before = e.copy()
    feedback.register(json.dumps(raw), before, files, "rhs", 2, trials=trials)
    notice = feedback.register(json.dumps(raw | dict(candidates=bad)), e, files, "rhs", 2, trials=trials)
    assert "rejected" in notice and "forecast" not in e
    assert not feedback.commit([before,e],files)


@pytest.mark.parametrize("bench,reply,guess", [
    ("ct",{"action":"withdraw"},"withdraw"),
    ("hanabi",{"move":{"action_type":"REVEAL_COLOR"}},"REVEAL_COLOR"),
])
def test_v3_retrospective_fit_cannot_cross_a_missing_reply(bench,reply,guess):
    moves = [{"player":"P0"},{"player":"P1",**reply},{"player":"P0"},{"player":"P1",**reply}]
    trials = json.dumps(dict(moves=moves, views=[[{},0],[{},1],[{},2]]))
    rows = feedback._candidates({"rule":{"value":guess,"past":[guess]*3}},trials,bench,"P0")
    assert rows["rule"] == dict(value=guess,fit_correct=1,fit_total=1)


def test_v3_online_counts_separate_from_fits_and_stable_after_restore():
    files = {"auto.py":b"code"}
    audit = []
    moves = [{"my_choice":0,"my_payoff":1,"opponent_choice":0}]*3
    for n,choice in enumerate((1,0,1)):
        e = dict(round=n+1,seat="s",exit_code=0,warning="",timed_out=False,truncated=False,
                 result_delivered=True,changed={},deleted=[])
        payload = dict(value=choice,round=n+1,version=digest(files["auto.py"]),
                       candidates={"old":{"value":1,"past":[0]*n}, "alt":{"value":0 if n else None}})
        history = json.dumps(dict(moves=moves[:n],views=[[{},i] for i in range(n)]))
        feedback.register(json.dumps(payload),e,files,"rhs",n,trials=history,show_candidates=True)
        assert feedback.commit([e],files)
        audit.append(e)
        stats = feedback.summarize(json.loads(json.dumps(audit)),files,"rhs",moves[:n+1],"s")
        assert feedback.needs_review(stats,n+2) == bool(choice)
        assert stats["candidate_scores"]["old"] == {"correct":0,"resolved":n+1}
    assert audit[-1]["forecast"]["candidates"]["old"]["fit_correct"] == 2
    assert stats["candidate_scores"]["alt"] == {"correct":2,"resolved":2}
    assert "old=0/3 alt=2/2" in feedback.render(stats,review=True)
    audit[-1]["forecast"]["version"] = "new"
    assert feedback.summarize(audit,files,"rhs",moves,"s")["candidate_scores"]["old"]["resolved"]==1


def test_v3_guest_receives_only_prior_contexts_and_rechecks_after_a_miss():
    if not social_tom_suite._docker_image_id("socialexec-ci:py312"):
        pytest.skip("Requires Docker")
    cmd = """cat >auto.py <<'PY'
import w
def guess(view):
    assert len(view['round_history']) == view['round']-1
    if not view['round_history']:
        return None
    return view['round_history'][-1]['opponent_choice']
def main(view):
    return 1 if view['round'] < 3 else 0
w.predict(main, candidates={'copy':guess,'other':main})
PY
python auto.py"""
    agent, msgs = player("SocialExecV3", [cmd,None,None,None,None])
    from socialrsi.workspace.shell_backend import ShellBackend
    agent.workspace.backend = ShellBackend()
    turns = [turn(agent,i).audit for i in range(1,5)]
    assert turns[0]["forecast"]["candidates"]["other"]["value"] == 1
    assert turns[0]["forecast"]["primary_function"]
    assert turns[2]["forecast"]["value"] == 0
    assert "Registered candidate hits: other=0/1" in msgs[2]
    assert "copy=0 fit=1/1" in msgs[3] and "other=0/2" in msgs[3]
    assert "Candidates (" not in msgs[4] and not turns[-1]["review_due"]
    assert not any("secret" in s for s in msgs)
    assert feedback.MARKER not in agent.workspace.files


def test_v3_missing_predictions_are_visible_and_not_counted_as_misses():
    assert "opponent_choice" in feedback.instruction("rhs",compare=True)
    assert "opponent_choice" not in feedback.instruction("ct",compare=True)
    assert "All skipped" in feedback._comparison({"x":{"value":None,"fit_total":0}})
    assert "All skipped" not in feedback._comparison({"x":{"value":0}})
