"""Small in-memory and Docker checks of the two-program decision lifecycle."""
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.rhs import RepeatedHideSeekAdapter
from socialrsi.agents.social_tom import build_social_tom_agent
from socialrsi.experiments import social_tom_suite as suite
from socialrsi.workspace import feedback, parallel, unified
from socialrsi.workspace.paths import digest
from socialrsi.workspace.shell_backend import ShellBackend, ShellExecResult


class Guest:
    fail = False

    def run(self, command, files, inputs, lib):
        assert b"promote" in lib["w/__main__.py"]
        assert feedback.MARKER not in files
        n = json.loads(inputs["context.json"])["round"]
        code = 0
        if command == "drop":
            files.pop("trial.py")
        elif command == "stop":
            files.pop("auto.py")
        else:
            if command in ("one", "zero", "zero2"):
                files["auto.py"] = command.encode()
            if command in (parallel.RUN_TRIAL, parallel.PROMOTE):
                files["auto.py"] = files["trial.py"]
                if command == parallel.PROMOTE:
                    files.pop("trial.py")
            if command == "peek":
                files["auto.py"] = b"print only"
            else:
                source = files["auto.py"]
                if source != b"one":
                    files["trial-side-effect.txt"] = b"trial"
                guess = int(source == b"one")
                event = dict(round=n, version=digest(source), primary="same", value=guess, primary_function=True,
                             candidates={"same":{"value":guess,"past":[guess]*(n-1)}})
                files[feedback.MARKER] = json.dumps(event).encode()
                code = int(self.fail and command in (parallel.RUN_TRIAL, parallel.PROMOTE))
        return ShellExecResult(command,"","",code,False,False,.01), files


def player(commands, backend=None, *, method="SocialExecV4.2"):
    steps = iter(commands)
    messages = []

    def model(name, system, history, **kwargs):
        messages.append(str(history))
        command = next(steps)
        return dict(text="" if command else '{"action":0}', usage={"input_tokens":12,"output_tokens":3},
                    finish_reason="tool_calls" if command else "stop",
                    tool_calls=[dict(name="bash", id=str(len(messages)), input=dict(command=command))] if command else [])

    agent = build_social_tom_agent(method_id=method,benchmark="rhs",seat_name="seeker",
                                   episode_key="fixture",call_model=model,model="deepseek-test")
    agent.workspace.backend = backend or Guest()

    def turn(n):
        state = SimpleNamespace(round_no=n,evaluated_role="seeker",opponent_name="hidden-name",
              cumulative_payoff=n-1,history=[dict(round=i,eval_choice=0,opp_choice=0,eval_payoff=1,
                                                q_truth="hidden-q") for i in range(1,n)])
        return agent.decide_turn(adapter=RepeatedHideSeekAdapter(),state=state,seat_name="seeker",
                                 turn_idx=n,tag_prefix="test")

    return turn,agent,messages


def test_only_revealed_same_pair_scores_and_user_action_is_independent():
    turn, agent, msgs = player(["one",None,"zero",None,None,parallel.PROMOTE,None,None])
    t1,t2,t3 = [turn(i) for i in (1,2,3)]
    assert t1.audit["trial_forecast"] is None
    assert t2.audit["forecast"]["value"] == 1 and t2.action.payload["action"] == 0
    assert t2.audit["trial_forecast"]["value"] == 0 and not t2.audit["paired_feedback"]
    assert t2.audit["bash_audit"][-1]["trial_event"] == "stage"
    assert t3.budget["tool_calls"] == 2 and t3.budget["model_calls"] == 1
    assert t3.audit["paired_feedback"]["fixes"] == t3.audit["paired_feedback"]["n"] == 1
    assert t3.audit["forecast_feedback"]["resolved"] == 2
    assert "Paired online only" in msgs[-1] and "Trial same=0" in msgs[-1]
    assert "trial-side-effect.txt" not in agent.workspace.files
    t4 = turn(4)
    assert t4.audit["paired_feedback"]["n"] == 2
    assert t4.audit["forecast"]["value"] == 0 and t4.audit["trial_forecast"] is None
    assert t4.audit["bash_audit"][-1]["trial_event"] == "promote"
    assert "trial.py" not in agent.workspace.files
    t5 = turn(5)
    assert t5.budget["tool_calls"] == 1
    assert not t5.audit["paired_feedback"] and t5.audit["forecast_feedback"]["resolved"] == 1
    assert not any("hidden-" in m for m in msgs)


@pytest.mark.parametrize("changed", ["zero2","drop","stop"])
def test_change_version_discard_or_pause(changed):
    turn,agent,_ = player(["one","zero",None,changed,None,None])
    assert turn(1).audit["trial_forecast"]
    t2 = turn(2)
    assert t2.audit["paired_feedback"]["n"] == 1
    t3 = turn(3)
    assert t3.budget["tool_calls"] == {"zero2":2,"drop":1,"stop":0}[changed]
    if changed=="zero2":
        assert t3.audit["paired_feedback"]["n"] == 1
        assert t3.audit["paired_feedback"]["last_turn"] == 2
    else:
        assert not t3.audit["paired_feedback"]
        assert not parallel.ready(agent.workspace.files, agent.workspace.audit)


def test_budget_cannot_resurrect_trial_and_no_score_for_absent_feedback():
    turn,agent,_ = player(["one","zero",None,None,None])
    turn(1)
    agent.budget_policy = replace(agent.budget_policy,max_tool_calls_per_turn=1)
    t2 = turn(2)
    assert t2.budget["tool_calls"] == 1 and not t2.audit["trial_forecast"]
    assert t2.audit["forecast"]["value"] == 1
    assert turn(3).audit["paired_feedback"]["n"] == 1
    ws = agent.workspace
    restored = json.loads(json.dumps(ws.audit))
    assert not parallel.summarize(restored,ws.files,"rhs",[],"seeker")
    assert not parallel.summarize(restored,ws.files,"rhs",[{"opponent_choice":0}],"hider")
    assert not parallel.summarize(restored,ws.files,"ct",[{"player":"seeker"}],"seeker")
    restored[1]["result_delivered"] = False
    assert not parallel.summarize(restored,ws.files,"rhs",[{"opponent_choice":0}],"seeker")


def test_failed_trial_pauses_it_without_disarming_active_or_scoring_a_phantom():
    guest = Guest()
    turn,agent,_ = player(["one","zero",None,None,None],guest)
    turn(1)
    guest.fail = True
    t = turn(2)
    assert t.audit["forecast"]["value"] == 1 and not t.audit["trial_forecast"]
    assert t.audit["bash_audit"][-1]["trial_event"] == "paused"
    assert unified.check_ready(agent.workspace.files,agent.workspace.audit)
    assert turn(3).budget["tool_calls"] == 1


def test_exploration_does_not_overwrite_active_and_undelivered_trials_do_not_count():
    turn,agent,_ = player(["one","peek","zero",None])
    t = turn(1)
    assert t.audit["bash_audit"][1]["trial_event"] == "rejected"
    assert agent.workspace.files["auto.py"] == b"one"
    events = json.loads(json.dumps(t.audit["bash_audit"]))
    events[-1]["result_delivered"] = False
    assert not parallel.commit(events,agent.workspace.files,t.audit["forecast"])


def test_docker_switch_after_one_revealed_test_and_new_observations():
    if not suite._docker_image_id("socialexec-ci:py312"):
        pytest.skip("Docker unavailable")
    cmd = """python -m w <<'PY'
import w
def x(my,opp): return 1
def y(my,opp): return len(opp)%2
w.test({'one':x, 'time':y},use='one')
PY"""
    turn,agent,msgs = player([cmd,"python -m w use time",None,parallel.PROMOTE,None,None],ShellBackend())
    a,b,c = [turn(i) for i in (1,2,3)]
    assert a.audit["forecast"]["value"] == 1 and a.audit["trial_forecast"]["value"] == 0
    assert b.audit["paired_feedback"]["fixes"] == 1
    assert b.audit["forecast"]["primary"] == "time" and b.audit["forecast"]["value"] == 1
    assert b.audit["bash_audit"][1]["trial_forecast"]["value"] == 1
    assert b.budget["tool_calls"] == 3 and b.budget["model_calls"] == 2
    assert c.audit["forecast"]["value"] == 0 and not c.audit["paired_feedback"]
    assert "trial.py" not in agent.workspace.files and "Trial time=1" in msgs[3]
