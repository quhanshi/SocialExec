"""V4.6 CT projections, outcome arithmetic, and private comparison lifecycle."""
from copy import deepcopy
import json
import math
from types import SimpleNamespace

import pytest

from socialrsi.agents.social_tom.methods import allowed_methods_for_benchmark, resolve_method_id
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.experiments import ct, social_tom_suite as suite
from socialrsi.workspace import branches, ct_offers
from socialrsi.workspace.paths import digest
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellExecResult

NEW = "socialexec_v46"
OLD = "socialexec_v45"


def state():
    # Real CT color order and rule units. All inputs here are visible to P0.
    return dict(board=[[0,4,1,2,0],[4,4,1,1,1],[2,1,0,3,2],[4,0,2,3,1],[1,1,0,4,4]],
                color_names=["White","Black","Magenta","Gray","Yellow"], own_goal=[4,0],
                total_chip_pool=[2,1,2,2,1],own_initial_chips=[1,0,2,1,0],own_initial_utility=300,
                incoming_offer_for_me=[0,0,1,1,1],can_accept=True,actions_elapsed=2,max_actions=100,
                rules=dict(start=[2,2],net_step_points=100,unused_chip_points=50,goal_bonus=500,action_cost=1))


def moves():
    return [dict(id=1,player="P0",action="propose",offer_for_actor=[1,1,1,0,1]),
            dict(id=2,player="P1",action="propose",offer_for_actor=[2,1,1,1,0])]


def workspace(method,backend=None):
    ws=ShellWorkspace(episode="ct",seat="P0",backend=backend,**workspace_options(method))
    ws.forecast_benchmark="ct"
    return ws


def begin(ws,view,history,index):
    ws.begin_turn(context=dict(seat="P0",round=index),parameters=view,history=[],events=[],public_moves=history)


def test_only_opted_in_ct_arm_gets_catalogue_and_source_hashes(monkeypatch):
    assert resolve_method_id("SocialExecV4.6",benchmark="ct")==NEW
    for bench in ("rhs","hanabi","craft","enact"):
        assert NEW not in allowed_methods_for_benchmark(bench)
        with pytest.raises(ValueError,match="CT-specific"):
            resolve_method_id("SocialExecV4.6",benchmark=bench)
    with pytest.raises(ValueError,match="V4.5"):
        ShellWorkspace(episode="ct",seat="P0",ct_offers=True)
    monkeypatch.setattr(suite,"_docker_image_id",lambda _: "offline")
    args=SimpleNamespace(split="smoke",limit=1,seats=["P0"],opponents=["ToM0"],arms=[OLD,NEW])
    manifest=ct.build_manifest(ct.plan(args))
    old,new=[manifest["shell_workspaces"][k] for k in (OLD,NEW)]
    assert "ct_offers" not in old and old["revision"]==8
    assert new["ct_offers"] and new["revision"]==12 and new["ct_reply_guide"] and new["ct_call_guide"]
    assert new["adjustable_preview"] and "preview_chars" in new["tool"]["input_schema"]["properties"]
    assert not manifest.get("domain_tools")
    prior=dict(workspace_options(NEW),adjustable_preview=False)
    v11=ShellWorkspace(episode="ct",seat="P0",**prior).manifest()
    assert v11["revision"]==11 and v11["tool"]==old["tool"]
    prior["ct_call_guide"]=False
    assert ShellWorkspace(episode="ct",seat="P0",**prior).manifest()["revision"]==10
    prior["ct_reply_guide"]=False
    assert ShellWorkspace(episode="ct",seat="P0",**prior).manifest()["revision"]==9
    assert old["library_sha256"]["w/__init__.py"]!=new["library_sha256"]["w/__init__.py"]
    assert all("src/socialrsi/workspace/"+p in manifest["hashes"]
               for p in ("branches.py","ct_offers.py","domain.py","shell_lib/w/pool.py"))
    for method in (OLD,NEW):
        ws=workspace(method)
        begin(ws,state(),moves(),2)
        assert ("ct_offers" in json.loads(ws._inputs["trials.json"]))==(method==NEW)
        assert "ct_offers" not in json.loads(ws._inputs["context.json"])


def test_canonical_actions_receipt_and_visible_only():
    view,history=state(),moves()
    data=ct_offers.catalogue(view,history,"P0")
    assert view==state() and history==moves()
    extra=dict(view,other_goal="private",opponent_type="test",truth="unavailable")
    assert ct_offers.catalogue(extra,history,"P0")==data
    rows={tuple(v):(net,d,count) for v,net,d,count in data["proposals"]}
    assert len(rows)==len(data["proposals"])==106
    assert tuple(view["own_initial_chips"]) not in rows and tuple(view["incoming_offer_for_me"]) not in rows
    assert rows[1,1,1,0,1]==(596,3,1)
    assert (data["accept"],data["withdraw"],data["decline"])==(-103,-3,-4)
    evidence=ct_offers.preview(data)
    assert {tuple(v) for v,net,d,c in evidence["shown"]}=={(0,1,1,1,1),(1,0,1,1,1)}
    assert all((net,d,c)==(46,1,0) for v,net,d,c in evidence["shown"])
    assert "countered" in evidence["text"] and len(evidence["text"])<640
    with pytest.raises(ValueError,match="history"):
        ct_offers.catalogue(view,history+[history[-1]],"P0")


def test_last_move_cannot_earn_a_fictional_acceptance():
    view=dict(state(),max_actions=3)
    info=ct_offers.catalogue(view,moves(),"P0")
    assert not info["proposals"] and "times out" in ct_offers.preview(info)["text"]
    row={"action":{"action":"propose","offer":[1,1,1,0,1]},"responses":[["end",1,99]],"terminal":True}
    table={"rows":[row],"cursor":2}
    ct_offers.reconcile(table,info,None)
    assert row["low"]==row["expected"]==row["high"]==-3


@pytest.mark.parametrize("limit,continuation",[(4,-4),(100,12)])
def test_replace_only_rule_determined_values_and_retain_probabilities(limit,continuation):
    data=ct_offers.catalogue(dict(state(),max_actions=limit),moves(),"P0")
    row={"action":{"action":"propose","offer":[1,1,1,0,1]},"terminal":False,
         "responses":[["withdraw",.1,99],["propose",.6,12],["accept",.3,0]]}
    table={"cursor":2,"rows":[row],"varies_by_action":None}
    prior=dict(cursor=0,rows=[deepcopy(row)])
    ct_offers.reconcile(table,data,prior)
    assert row["responses"]==[["withdraw",.1,-4],["propose",.6,continuation],["accept",.3,596]]
    assert row["expected"]==pytest.approx(-.4+.6*continuation+.3*596)
    assert prior["rows"][0]["responses"][-1][-1]==0
    assert table["ct_checks"]["same_probabilities"]==table["ct_checks"]["countered"]==[1]
    assert "Unchanged reply probabilities" in branches.preview(table)


class Guest:
    def run(self,command,files,inputs,lib):
        if command!=branches.RUN:
            files[branches.SCRIPT]=command.encode()
        rows=[dict(action={"action":"withdraw"},responses=[["end",1,-1]]),
              dict(action={"action":"propose","offer":[1,1,1,0,1]},
                   responses=[["accept",.4,598],["withdraw",.6,-2]])]
        if command=="invalid":
            rows[1]["responses"][0][1]=1.5
        files[branches.MARKER]=json.dumps(dict(rows=rows,round=json.loads(inputs["context.json"])["round"],
                                              version=digest(files[branches.SCRIPT]))).encode()
        return ShellExecResult(command,"","",0,False,False,.01),files


def test_scheduled_repricing_preserves_seed_and_rejects_invalid_replacement():
    ws=workspace(NEW,Guest())
    view=dict(state(),actions_elapsed=0,can_accept=False,incoming_offer_for_me=None)
    begin(ws,view,[],1)
    ws.dispatch("bash",{"command":"install"})
    ws.audit[-1]["result_delivered"]=True
    first=ws.audit[-1]["comparison"]
    assert first["rows"][0]["expected"]==-1 and not first["ct_checks"]["corrections"]
    begin(ws,state(),moves(),2)
    receipt=ws.dispatch("bash",{"command":branches.RUN},scheduled=True)
    entry=ws.audit[-1]
    entry["result_delivered"]=True
    current=entry["comparison"]
    assert current["version"]==first["version"] and len(current["ct_checks"]["corrections"])==3
    assert "Previously countered rows [2]" in receipt and "Unchanged reply probabilities" in receipt
    assert math.isclose(current["rows"][1]["expected"],.4*596-.6*4)
    assert "ct_offers" not in ws._views[0][0]
    ws.dispatch("bash",{"command":"invalid"})
    assert ws.files[branches.SCRIPT]==b"install" and "comparison_error" in ws.audit[-1]
    # A rejected manual replacement keeps the last valid table at this decision.
    decision=branches.commit(ws.audit[-2:],ws.files,{"payload":{"action":"withdraw"}})
    assert decision["selected"]==0 and decision["version"]==first["version"] and decision["call"]==1
    assert "comparison_committed" not in ws.audit[-1]


def test_ambiguous_response_rejected_with_row_and_valid_keys_only_when_opted_in():
    files={branches.SCRIPT:b"ct_program"}
    entry=dict(round=2,exit_code=0,truncated=False,timed_out=False,warning="")
    items=[dict(action={"action":"withdraw"},responses=[["end",1,-3]]),
           dict(action={"action":"propose","offer":[1,0,1,1,1]},responses=[["end",.3,46],["propose",.7,1]])]
    def attempt(*,guided):
        raw=json.dumps(dict(round=2,version=digest(files[branches.SCRIPT]),rows=items)).encode()
        return branches.validate(raw,entry,files,"ct",2,state(),ct_reply_guide=guided)
    with pytest.raises(ValueError,match="^Unexpected reply type$"):
        attempt(guided=False)
    with pytest.raises(ValueError,match="Row 2.*accept, withdraw or propose") as err:
        attempt(guided=True)
    assert len(str(err.value))<=150
    items[1]["responses"][0][0]="accept"
    assert attempt(guided=True)==attempt(guided=False)
    items[0]["responses"][0][0]="accept"
    with pytest.raises(ValueError,match="Row 1.*'end'"):
        attempt(guided=True)
    assert "Every action ends play" in ct_offers.instruction(True,dict(state(),max_actions=3))
    assert "their replies" in ct_offers.instruction(False,state())


@pytest.mark.parametrize("kind", ["dict", "list"])
def test_missing_comparison_hint_is_local_bounded_and_fails_closed(kind):
    entry=dict(exit_code=1,warning="",timed_out=False,truncated=False,stdout="",
               stderr=("guest string\nscenarios = outcomes(deepcopy(action))\n"
                       f"TypeError: '{kind}' object is not callable\n"))
    hint=ct_offers.missing_comparison(entry)
    assert "def outcomes(action)" in hint and "guest string" not in hint and len(hint)<=150
    assert ct_offers.missing_comparison(dict(entry,timed_out=True)) is None
    assert ct_offers.missing_comparison(dict(entry,stderr="other error")) is None
    assert ct_offers.missing_comparison(dict(entry,exit_code=0,stdout="",stderr="")) is None
    printed=ct_offers.missing_comparison(dict(entry,exit_code=0,stdout="untrusted",stderr=""))
    assert "python -" in printed and "untrusted" not in printed and len(printed)<=150
    with pytest.raises(ValueError,match="reply guidance"):
        ShellWorkspace(episode="ct",seat="P0",ct_call_guide=True)
