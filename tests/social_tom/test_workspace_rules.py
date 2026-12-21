"""V4 binding, same-view comparisons and safe changes to the model's program."""
import json
from types import SimpleNamespace

import pytest

from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.experiments import ct, hanabi, rhs, social_tom_suite as suite
from socialrsi.workspace import feedback, rules, unified
from socialrsi.workspace.paths import digest
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellExecResult


def record():
    return dict(round=5, seat="s", exit_code=0, warning="", truncated=False, timed_out=False,
                changed={}, deleted=[], result_delivered=True)


def payload():
    return dict(primary="a", primary_function=True, value=1, round=5, version=digest(b"v"),
                candidates={"a": dict(value=1, past=[None, 1, 0, 1]),
                            "b": dict(value=0, past=[0, 0, 1, 1]),
                            "c": dict(value=1, past=[0, None, None, 0])})


def register(data, e):
    trials = dict(moves=[dict(opponent_choice=v) for v in (1,0,0,0)],
                  views=[[{"round": i+1}, i] for i in range(4)])
    return feedback.register(json.dumps(data), e, {"auto.py": b"v"}, "rhs", 4,
                             trials=json.dumps(trials), bind_rules=True)


def test_common_coverage_and_misses_are_distinct_from_online_accuracy():
    e = record()
    msg = register(payload(), e)
    f = feedback.commit([e], {"auto.py":b"v"})
    assert f["distribution"] == {"1": 2, "0": 1} and f["primary"] == "a"
    a,b,c = f["candidates"].values()
    assert a["fit_total"] == 3 and a["fit_correct"] == 1
    assert [r["turn"] for r in a["exceptions"]] == [2,4]
    assert (b["overlap"], b["gains"], b["losses"]) == (3,1,1)
    assert (c["overlap"], c["gains"], c["losses"]) == (1,1,0)
    assert "t2 1->0" in msg and "t4 1->0" in msg and "+1/-1 on 3" in msg
    moves = [dict(my_choice=0, opponent_choice=0, my_payoff=1)]*5
    assert not feedback.summarize([e], {}, "rhs", moves[:4], "s")
    restored = feedback.summarize(json.loads(json.dumps([e,e])), {"auto.py":b"v"}, "rhs", moves, "s")
    assert restored["resolved"] == 1 and restored["correct"] == 0
    assert restored["payoff"] == 1 and "Matched: b" in rules.resolved(restored, True)


@pytest.mark.parametrize("change", [{"primary": "b"}, {"primary": "missing"}, {"primary": []},
    {"primary_function": 1}, {"candidates":{"a":{"value":1}}}, {"version":"old"}, {"value":True},
    {"candidates":{"a":{"value":1, "past":[0,0,True,1]}}}, {"round":4}, {"candidates":None}])
def test_untrusted_marker_rejected(change):
    e = record()
    assert "rejected" in register(payload() | change, e)
    assert "forecast" not in e and e["forecast_attempted"]


@pytest.mark.parametrize("bench,value,reply", [("ct","accept",dict(action="accept")),
    ("hanabi","PLAY",dict(move=dict(action_type="PLAY")))])
def test_no_crossing_next_view(bench,value,reply):
    trials = dict(moves=[{"player":"s"},{"player":"s"},{"player":"x",**reply}],
                  views=[[{"round":1},0],[{"round":2},1]])
    e = record()
    data = payload() | dict(value=value,candidates={"a":dict(value=value,past=[value,value])})
    feedback.register(json.dumps(data),e,{"auto.py":b"v"},bench,3,trials=json.dumps(trials),bind_rules=True)
    assert e["forecast"]["candidates"]["a"]["fit_total"] == 1
    assert "my,opp" not in rules.instruction(bench)


@pytest.mark.parametrize("exp", [rhs,ct,hanabi])
def test_manifest_isolation(exp,monkeypatch):
    monkeypatch.setattr(suite, "_docker_image_id", lambda _: "offline")
    monkeypatch.setattr(hanabi, "hle_image_id", lambda _: "offline")
    args = SimpleNamespace(split="smoke",limit=1,roles=["seeker"],seats=["P0"],
                           opponents=["WSLS" if exp is rhs else "ToM0"],partners=["hle_simple"],
                           arms=["SocialExecV3","SocialExecV4","SocialExecV4+Domain"])
    m = exp.build_manifest(exp.plan(args))
    w = m["shell_workspaces"]
    assert m["domain_tools"]["arms"] == ["socialexec_v4_domain"]
    assert w["socialexec_v4"]["protocol"] == "socialexec_workspace_v4"
    assert w["socialexec_v4"]["bind_rules"] and "bind_rules" not in w["socialexec_v3"]
    assert "w/__main__.py" not in w["socialexec_v3"]["library_sha256"]
    assert "src/socialrsi/workspace/rules.py" in m["hashes"]


def workspace(backend=None):
    ws = ShellWorkspace(episode="fixture",seat="s",backend=backend,**workspace_options("socialexec_v4"))
    ws.forecast_benchmark = "rhs"
    for n in range(1,6):
        hist = [dict(my_choice=1-y, opponent_choice=y, my_payoff=-1,round=i)
                for i,y in enumerate((1,0,0,0)[:n-1],1)]
        ws.begin_turn(context={"round":n,"seat":"s"},history=[],events=[],public_moves=hist,
                      parameters={"round_history":hist})
    return ws


def test_invalid_replacement_restores_armed_snapshot():
    class Guest:
        def run(self, command, files, *_):
            files["auto.py"] = command.encode()
            files[feedback.MARKER] = json.dumps(payload()).encode()
            return ShellExecResult(command,"","",0,False,False,.02), files
    ws = workspace(Guest())
    ws.dispatch("bash", {"command":"v"})
    assert unified.check_ready(ws.files,ws.audit)
    assert "rejected" in ws.dispatch("bash", {"command":"bad"})
    assert ws.files == {"auto.py":b"v"} and unified.check_ready(ws.files,ws.audit)
    assert ws.audit[-1]["rolled_back"] and "forecast" not in ws.audit[-1]


def test_replacement_compares_with_first_primary_even_after_name_disappears():
    class Guest:
        def run(self, command, files, *_):
            files["auto.py"] = command.encode()
            data = payload() | dict(version=digest(files["auto.py"]))
            if command == "replacement":
                data.update(primary="different", value=0,
                            candidates={"different":dict(value=0,past=[0,0,1,1])})
            if command != "print only":
                files[feedback.MARKER] = json.dumps(data).encode()
            return ShellExecResult(command, "x"*5000,"",0,False,False,.02), files
    ws = workspace(Guest())
    ws.dispatch("bash", {"command":"first"})
    assert "restored" in ws.dispatch("bash", {"command":"print only"})
    assert ws.files["auto.py"] == b"first" and unified.check_ready(ws.files,ws.audit)
    receipt = ws.dispatch("bash", {"command":"replacement"})
    assert "would fix 1, break 1 on 3" in receipt and len(receipt) < 900
    assert len(ws.audit[-1]["stdout"]) == 5000 and ws.audit[-1]["preview_clipped"]
    assert ws.audit[-1]["forecast"]["revision"]["previous"] == "a"


def test_large_comparison_is_bounded_and_preserves_primary():
    names = ["long_candidate_"+str(i) for i in range(10)]
    row = dict(value="REVEAL_COLOR",past=["REVEAL_COLOR"]*64)
    data = payload() | dict(value="REVEAL_RANK",primary=names[-1],
        candidates={k:row for k in names} | {names[-1]:dict(value="REVEAL_RANK",past=["REVEAL_RANK"]*64)})
    trials = dict(views=[[{"round":i+1},i*2] for i in range(64)],
                  moves=[{"player":"s"},{"player":"p","move":{"action_type":"REVEAL_COLOR"}}]*64)
    e = record()
    msg = feedback.register(json.dumps(data),e,{"auto.py":b"v"},"hanabi",128,
                            trials=json.dumps(trials),bind_rules=True)
    assert len(msg) <= 750 and all(k in msg for k in names)
    assert e["forecast"]["candidates"][names[0]]["gains"] == 64
    assert "rejected" in feedback.register(json.dumps(data),record(),{"auto.py":b"v"},"hanabi",128,
                                           trials=json.dumps(trials))


def test_real_guest_lifecycle():
    if not suite._docker_image_id("socialexec-ci:py312"):
        pytest.skip("Requires Docker")
    ws = workspace()
    def run(cmd):
        return ws.dispatch("bash", {"command":cmd})
    code = """python -m w <<'PY'
import w
def f(my,opp): return my[-1] if my else None
def g(my,opp): return opp[-1] if opp else None
w.test({'x': f, 'y': g}, use='x', checks=[('x', ([1],[0]), 1)])
PY"""
    assert "primary x predicts 1" in run(code)
    assert "primary y predicts 0" in run("python -m w use y")
    assert "primary y predicts 0" in run("python auto.py")
    assert "Check failed" in run(code.replace("]), 1)", "]), 0)"))
    assert unified.check_ready(ws.files,ws.audit)
    assert "Unknown rule" in run("python -m w use bad")
    assert "Call w.test once" in run(code.replace("\nPY", "\nw.test({'x': f},use='x')\nPY"))
    assert feedback.MARKER not in ws.files
    assert ws.files["auto.py"].startswith(b"# w.use=y")
    assert "primary h8 predicts 0" in run("""python -m w <<'PY'
import w
w.test({f'h{i}': (lambda my,opp,k=i: k%2) for i in range(9)},use='h8')
PY""")
