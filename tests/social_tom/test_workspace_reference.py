"""Single fixed prompt block, unchanged capabilities and executable workspace examples."""
from dataclasses import replace
import json
import re
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.rhs import RepeatedHideSeekAdapter
from socialrsi.agents.social_tom import build_social_tom_agent
from socialrsi.agents.social_tom.methods import (
    METHOD_SOCIALEXEC as S, METHOD_SOCIALEXEC_DOMAIN as SD, SOCIAL_TOM_BUDGET_POLICY,
)
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.experiments import social_tom_suite as suite
from socialrsi.workspace import reference
from socialrsi.workspace.paths import digest
from socialrsi.workspace.shell import ShellWorkspace
from tests.social_tom.test_action_branches import Guest
from tests.social_tom.test_ct_offers import begin, moves, state


def workspace(benchmark, method, revision):
    return ShellWorkspace(episode="example", seat="P0" if benchmark=="ct" else "seeker",
                          **workspace_options(method, control_revision=revision, benchmark=benchmark))


def test_invalid_reference_configuration():
    with pytest.raises(ValueError, match="nonempty"):
        ShellWorkspace(episode="example", seat="P0", api_reference=" ")
    with pytest.raises(ValueError, match="action comparisons"):
        ShellWorkspace(episode="example", seat="P0", api_reference="example")
    with pytest.raises(ValueError, match="Unsupported"):
        reference.render("hanabi", domain=False)


@pytest.mark.parametrize("benchmark", ["ct", "rhs"])
@pytest.mark.parametrize("method", [S, SD])
def test_reference_is_scoped_and_legacy_contract_is_retained(benchmark, method):
    current = workspace(benchmark, method, 13)
    previous = workspace(benchmark, method, 12)
    guide = current.api_reference
    assert guide == reference.render(benchmark, domain=method == SD)
    assert ("w.offers" in guide) == (benchmark == "ct" and method == SD)
    assert ("domain" in guide) == (method == SD)
    assert ("opponent_choice" in guide) == (benchmark == "rhs")
    assert ("incoming_offer_for_me" in guide) == (benchmark == "ct")
    assert "Only auto.py" not in guide
    preview = current.tool["input_schema"]["properties"]["preview_chars"]
    assert f"{preview['minimum']}-{preview['maximum']}" in guide
    assert guide.count("python -m w compare") == 1 and "w.moves = history" in guide
    assert "python -m w domain" not in guide
    assert current._lib["README.md"] == guide.encode()
    assert current.tool == previous.tool and previous.api_reference is None
    assert {k for k,v in current._lib.items() if previous._lib[k]!=v} == {"README.md"}
    now, old = current.manifest(), previous.manifest()
    assert now.pop("revision")==13 and old.pop("revision")==12
    assert now.pop("api_reference_sha256")==digest(guide.encode())==now["library_sha256"].pop("README.md")
    old["library_sha256"].pop("README.md")
    assert now==old


def agent_and_requests(method, revision, commands):
    steps = iter(commands)
    requests = []

    def call(model, system, messages, tools=None, **kw):
        requests.append((system, json.dumps(messages), tools))
        cmd = next(steps)
        args = cmd if isinstance(cmd,dict) else dict(command=cmd)
        return dict(text="" if cmd else '{"action":0}', usage={"input_tokens":5,"output_tokens":2},
                    finish_reason="tool_calls" if cmd else "stop",
                    tool_calls=[dict(name="bash",id="call",input=args)] if cmd else [])

    agent = build_social_tom_agent(
        method_id=method, benchmark="rhs", seat_name="seeker", episode_key="unit",
        call_model=call, model="deepseek-test", control_revision=revision,
        budget_policy=replace(SOCIAL_TOM_BUDGET_POLICY, max_tool_calls_per_turn=1, max_private_steps_per_turn=1))
    if getattr(agent,"workspace",None) is not None:
        agent.workspace.backend = Guest()

    def turn(n):
        current = SimpleNamespace(round_no=n, evaluated_role="seeker", opponent_name="hidden-name",
            cumulative_payoff=n-1, history=[dict(round=i,eval_choice=0,opp_choice=0,eval_payoff=1,
                                                 q_truth="hidden-q") for i in range(1,n)])
        return agent.decide_turn(adapter=RepeatedHideSeekAdapter(),state=current,seat_name="seeker",
                                 turn_idx=n,tag_prefix="offline")
    return agent, turn, requests


@pytest.mark.parametrize("revision", [12,13,14])
def test_unexecuted_calls_have_private_turn_local_metadata(revision):
    cmd = {"command":"python3 -m w compare <<'PY'\n# private code\nPY", "preview_chars":5000}
    agent, turn, requests = agent_and_requests(S, revision, [cmd, None, None])
    first = turn(1)
    second = turn(2)
    assert first.budget["tool_calls"]==1 and not first.audit["bash_audit"]
    assert first.audit["bash_rejections"]==[
        dict(call=1,reason="preview_above_max",comparison_command=True)]
    assert not agent.workspace.files and "bash_rejections" not in second.audit
    assert "preview_chars must be an integer" in requests[1][1]
    assert "private code" not in requests[2][1] and "preview_above_max" not in str(requests)


@pytest.mark.parametrize("method", [S, SD])
@pytest.mark.parametrize("revision", [13,14])
def test_single_reference_across_closing_and_scheduled_run(method, revision):
    agent, turn, requests = agent_and_requests(method,revision,["install", None, None])
    first, second = turn(1), turn(2)
    assert first.budget["model_calls"]==2 and second.budget["model_calls"]==1
    assert len(requests)==3 and requests[0][2] and not requests[1][2]
    assert len({s for s,_,_ in requests})==1
    guide=agent.workspace.api_reference
    for system,messages,_ in requests:
        assert system.count(guide)==1 and system.endswith(guide)
        assert "Private workspace reference" not in messages
        assert "For a comparison, use one Bash call" not in system and "c keys:" not in system
    assert "hidden-name" not in str(requests) and "hidden-q" not in str(requests)
    assert "Previous comparison" not in requests[0][1] and "Previous comparison" in requests[-1][1]
    assert second.audit["comparison_feedback"]["turn"]==1
    assert second.audit["bash_audit"][0]["scheduled_check"]
    assert first.audit["api_reference_sha256"]==second.audit["api_reference_sha256"]==digest(guide.encode())


@pytest.mark.parametrize("method", ["A","DomainTools"])
def test_non_programming_controls_unchanged(method):
    snapshots=[]
    for revision in (12,13,14):
        _,turn,requests=agent_and_requests(method,revision,[None])
        assert "api_reference_sha256" not in turn(1).audit
        snapshots.append(requests)
    assert snapshots[0]==snapshots[1]==snapshots[2] and "Private workspace reference" not in str(snapshots)


@pytest.mark.parametrize("benchmark", ["ct", "rhs"])
@pytest.mark.parametrize("method", [S, SD])
def test_runnable_guide_only_changes_the_template(benchmark, method):
    before, after = [workspace(benchmark, method, rev) for rev in (13,14)]
    assert before.api_reference == reference.render(benchmark,domain=method==SD)
    guide = after.api_reference
    assert "def outcomes(a):" in guide and "# Define actions" not in guide
    assert ("c['total_chip_pool']" in guide)==(benchmark=="ct")
    assert ("domain" in guide)==(method==SD)
    assert before.api_reference.split("Save and run")[0] == guide.split("Save and run")[0]
    assert before.api_reference.split("Call w.branches once")[1] == guide.split("Call w.branches once")[1]
    assert after._lib["README.md"]==guide.encode() and after.tool==before.tool
    assert {k for k in after._lib if after._lib[k]!=before._lib[k]}=={"README.md"}
    assert after.manifest()["revision"]==14 and before.manifest()["revision"]==13
    assert "[1,0,1,0,1]" not in guide and "595" not in guide


@pytest.mark.parametrize("benchmark,method,last", [("ct",S,False),("ct",S,True),("ct",SD,False),("rhs",S,False)])
def test_docker_r14_executes_verbatim(benchmark,method,last):
    if not suite._docker_image_id("socialexec-ci:py312"):
        pytest.skip("Docker unavailable")
    ws=workspace(benchmark,method,14)
    ws.forecast_benchmark=benchmark
    if benchmark=="ct":
        view=state()
        if last:
            view["actions_elapsed"]=view["max_actions"]-1
        begin(ws,view,moves(),2)
    else:
        ws.begin_turn(context={"seat":"seeker","round":1},parameters={"round_history":[]},
                      history=[],events=[],public_moves=[])
    cmd,=re.findall(r"^python -m w compare .*?^PY$",ws.api_reference,re.MULTILINE|re.DOTALL)
    ws.dispatch("bash",dict(command=cmd))
    record = ws.audit[-1]
    assert record["exit_code"]==0 and len(record["comparison"]["rows"])==2
    if method==S:
        assert all(row["expected"]==0 for row in record["comparison"]["rows"])
    if last:
        assert all(row["terminal"] for row in record["comparison"]["rows"])


@pytest.mark.parametrize("benchmark", ["ct","rhs"])
def test_docker_examples_match_reference(benchmark):
    if not suite._docker_image_id("socialexec-ci:py312"):
        pytest.skip("Docker unavailable")
    ws=workspace(benchmark,SD,13)
    ws.forecast_benchmark=benchmark
    if benchmark=="ct":
        begin(ws,state(),moves(),2)
        body="""actions=[{'action':'accept'},{'action':'withdraw'}]
assert w.offers and len(w.offers[0])==4
def outcomes(a):
    return {'end': (1,0)}"""
    else:
        rows=[dict(round=1,my_choice=1,opponent_choice=0,my_payoff=-1)]
        ws.begin_turn(context={"seat":"seeker","round":2},parameters={"round_history":rows},
                      history=[],events=[],public_moves=rows)
        body="""actions=[{'action':0},{'action':1}]
p=0.3
def outcomes(a):
    u0=1-2*a['action']
    u1=-u0
    return {0:(1-p,u0),1:(p,u1)}"""
    calc,template=re.findall(r"^python -.*?^PY$",ws.api_reference,re.MULTILINE|re.DOTALL)
    ws.dispatch("bash",dict(command=calc))
    assert ws.audit[-1]["exit_code"]==0 and ws.audit[-1]["stdout"].startswith("2 [")
    command=re.sub(r"^# Define actions.*$",body,template,flags=re.MULTILINE)
    ws.dispatch("bash",dict(command=command))
    assert ws.audit[-1]["exit_code"]==0 and len(ws.audit[-1]["comparison"]["rows"])==2
