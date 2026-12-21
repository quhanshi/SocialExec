"""V4.3 compact receipts, exact identity checks and unchanged legacy arms."""
from types import SimpleNamespace
import json
import pytest

from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.experiments import rhs, ct, hanabi, social_tom_suite as suite
from socialrsi.workspace import lean, parallel, feedback, unified
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend
from tests.social_tom.test_workspace_rules import payload, record
from tests.social_tom.test_parallel_rules import player


def test_group_only_observationally_identical_rows_and_keep_all_scores():
    obj = payload()
    c = obj["candidates"]
    c.update(twin=dict(c["a"]), inverse=dict(c["a"],value=0), skip=dict(c["a"],past=[1,None,0,1]))
    obj["reversed_args"] = ["b","name outside candidates",{"unknown":"no"}]
    e = record()
    trials = dict(moves=[dict(opponent_choice=v) for v in (1,0,0,0)],
                  views=[[{"round": i+1}, i] for i in range(4)])
    feedback.register(json.dumps(obj), e, {"auto.py":b"v"}, "rhs", 4, trials=json.dumps(trials),
                      bind_rules=True,lean_rules=True)
    f = e["forecast"]
    assert f["groups"] == [["a","twin"],["b"],["c"],["inverse"],["skip"]]
    assert len(f["candidates"])==6 and f["reversed_args"]==["b"]
    short = lean.describe(f,expanded=False)
    full = lean.describe(f,expanded=True)
    assert "a=twin" in short and "skip=1" not in short and "Alternatives" not in short
    assert "Check b" in short and "outside" not in short
    assert "skip=1" in full and "inverse=0" in full and "twin=1" not in full
    assert "(few)" in full
    assert f["candidates"]["a"]==f["candidates"]["twin"]


def test_reuse_promotion_and_feedback_remain_version_scoped():
    turn,agent,msgs = player(["one","zero",None,None,parallel.PROMOTE,None,None],method="SocialExecV4.3")
    one,two,three,four = [turn(i) for i in range(1,5)]
    assert "no samples" in msgs[1] and "Check b" not in msgs[1]
    assert one.audit["trial_forecast"]["value"]==0 and two.audit["paired_feedback"]["fixes"]==1
    assert all(row["evidence_mode"]=="expanded" for row in two.audit["bash_audit"])
    assert "Paired online only:" in msgs[3] and "trial same" in msgs[3]
    assert three.audit["forecast"]["value"]==0 and not three.audit["trial_forecast"]
    assert not four.audit["paired_feedback"]
    assert four.audit["bash_audit"][0]["evidence_mode"]=="brief"
    assert four.budget["tool_calls"]==1 and four.budget["model_calls"]==1
    assert "hidden-" not in str(msgs)
    assert "trial.py" not in agent.workspace.files


def test_current_details_only_match_same_turn_seat_version_and_cursor():
    turn,agent,_ = player(["one","zero",None],method="SocialExecV4.3")
    turn(1)
    ws = agent.workspace
    saved = lean.current_details(ws)
    assert "active same=1" in saved and "trial same=0" in saved
    ws.seat = "other"
    assert not lean.current_details(ws)
    ws.seat = "seeker"
    ws.move_count += 1
    assert not lean.current_details(ws)
    ws.move_count -= 1
    ws.files["trial.py"]=b"changed"
    assert "trial" not in lean.current_details(ws)
    ws.round += 1
    assert not lean.current_details(ws)


@pytest.mark.parametrize("exp", [rhs,ct,hanabi])
def test_opt_in_and_guest_isolation(exp,monkeypatch):
    monkeypatch.setattr(suite, "_docker_image_id", lambda _: "offline")
    monkeypatch.setattr(hanabi, "hle_image_id", lambda _: "offline")
    args=SimpleNamespace(split="smoke",limit=1,roles=["seeker"],seats=["P0"],
                         opponents=["WSLS" if exp is rhs else "ToM0"],partners=["hle_simple"],
                         arms=["SocialExecV4","SocialExecV4.2","SocialExecV4.3","SocialExecV4.4"])
    m=exp.build_manifest(exp.plan(args))
    w=m["shell_workspaces"]
    assert [w[k]["revision"] for k in ("socialexec_v4","socialexec_v42","socialexec_v43","socialexec_v44")]==[2,3,4,5]
    assert "reuse_first" not in w["socialexec_v43"] and w["socialexec_v44"]["reuse_first"]
    assert "src/socialrsi/workspace/shell_lib/w/reuse.py" in m["hashes"]
    assert "lean_rules" not in w["socialexec_v42"] and w["socialexec_v43"]["lean_rules"]
    assert "src/socialrsi/workspace/lean.py" in m["hashes"] and not m.get("domain_tools")
    assert "src/socialrsi/workspace/shell_lib/w/order.py" in m["hashes"]
    assert ("my,opp" in lean.instruction(exp.__name__.split(".")[-1]))==(exp is rhs)


def test_docker_warn_without_repairing_and_read_full_comparison():
    if not suite._docker_image_id("socialexec-ci:py312"):
        pytest.skip("Docker unavailable")
    cmd="""python -m w <<'PY'
import w
def rev(opp,my): return 1-opp[-1] if opp else 0
def same(my,opp): return 1-my[-1] if my else 0
def alt(my,opp): return opp[-1] if opp else 0
w.test({'rev':rev,'same':same,'alt':alt},use='rev')
PY"""
    ws = ShellWorkspace(episode="order",seat="s",backend=ShellBackend(),**workspace_options("socialexec_v43"))
    ws.forecast_benchmark = "rhs"
    moves = []
    for i in range(1,4):
        ws.begin_turn(context={"round":i,"seat":"s"},history=[],events=[],public_moves=moves,
                      parameters={"round_history":moves})
        if i==1:
            moves = [dict(round=1,my_choice=0,opponent_choice=1,my_payoff=-1)]
            continue
        if i==2:
            msg = ws.dispatch("bash",{"command":cmd})
            assert "Check rev:" in msg and "rev=same" in msg and "active rev=1" in msg
            # The third rule agrees with both so far, then diverges on the next view.
            assert "rev=same=alt" in msg
            moves = [*moves,dict(round=2,my_choice=1,opponent_choice=1,my_payoff=1)]
            continue
        assert not lean.current_details(ws)
        short = ws.dispatch("bash",{"command":unified.RUN_CHECK},scheduled=True)
        assert "active rev=0" in short and "Alternatives" not in short
        msg = ws.dispatch("bash",{"command":"cat _runs/rules.txt"})
        assert "Alternatives" in msg and "alt=1" in msg and "active rev=0" in msg
        assert len(ws.audit)==3 and ws.files.keys()=={"auto.py"}
        assert unified.check_ready(ws.files,ws.audit)
