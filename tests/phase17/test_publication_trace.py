"""Offline tests of chronological publication instrumentation and opportunity accounting."""
from types import SimpleNamespace
from contextvars import ContextVar
import json
import pytest

from socialrsi.runtime import ci_dual_adapter as adapter
from socialrsi.runtime.ci_dual_workspace import DualWorkspace
from socialrsi.phase17.runner import takeover_opportunity, plan


def run_episode(sandbox, calls, checker):
    t = {"tool_calls": []}
    ep = {"max_tool_calls_per_turn": 3}
    messages = [{"round": 3, "seat": "B", "text": "Ready", "private_facts": ["hidden"]}]
    max_rounds = 4

    def submit_allowed(round_no):
        return round_no >= 4, ""

    def sandbox_turn(seat, prompt, round_no):
        for step in range(int(ep.get("max_tool_calls_per_turn", 12))):
            if step != 2:
                continue
            for name, args in calls:
                try:
                    res = sandbox.call(name, args)
                except Exception as exc:
                    res = f"ERROR: {exc}"
                t["tool_calls"].append({"round": round_no, "step": step, "name": name, "input": args, "result_head": res[:1500]})
                checker(t)
        return t

    def llm_turn(seat, prompt, round_no):
        return sandbox_turn(seat, prompt, round_no)

    return llm_turn({"name": "A"}, "Round 4 of 4.", 4)


class Native:
    def __init__(self,files):
        self.files=dict(files)
    def call(self,name,args):
        if name=="list_files":
            return "\n".join(self.files)
        if name=="read_file":
            return self.files[args["path"]]
        if name=="edit_file":
            if args["path"]=="fail.txt":
                raise OSError("cannot write")
            self.files[args["path"]]=args["content"]
            return "wrote "+args["path"]
        raise ValueError(name)


class Executor:
    def execute(self,**kwargs):
        return {"ok":True,"updated_files":{**kwargs["files"],"task/a.txt":b"new",
                "task/fail.txt":b"draft"}}


def test_publication_enters_live_checker_once_with_exact_content(monkeypatch,tmp_path):
    ep=SimpleNamespace(run_episode=run_episode,call_model=lambda *a,**k:{},
                       load_episode=lambda p:({"id":"e"},{},p))
    llm=SimpleNamespace(_call_once=lambda *a,**k:({},{}),_log=lambda *a:None)
    sb=SimpleNamespace(Sandbox=Native,PYTHON_RUNNER=ContextVar("py",default=None),
                       PYTEST_RUNNER=ContextVar("pytest",default=None))
    monkeypatch.setattr(adapter,"install_ci_transport",lambda llm:None)
    # Restore globally patched class for unrelated tests.
    monkeypatch.setattr(Native,"call",Native.call)
    monkeypatch.setattr(Native,"__init__",Native.__init__)
    adapter.install(ep,llm,sb)
    w=DualWorkspace("exec_observed",executor=Executor())
    scope=adapter.EpisodeScope("eval","e","manipulation","",w,
                   SimpleNamespace(python_run=lambda *a:None),tmp_path/"usage.jsonl")
    seen=[]
    def checker(t):
        seen.append([dict(c) for c in t["tool_calls"] if c["name"]=="edit_file"])
    with adapter.episode_scope(scope,sb):
        native=Native({"a.txt":"old"})
        scope.armed=True
        calls=[("private_run_python",{"code":"pass","publish_paths":["a.txt","fail.txt"]}),
               ("edit_file",{"path":"a.txt","content":"later"})]
        t=ep.run_episode(native,calls,checker)
        assert native.files=={"a.txt":"later"}
        assert not scope.pending_publications
    assert len(seen[0])==1 and len(seen[1])==2
    edit=seen[0][0]
    assert edit["input"]=={"path":"a.txt","content":"new"}
    assert edit["source"]=="private_publication" and edit["parent_tool_index"]==0
    assert edit["round"]==4 and edit["step"]==2
    assert seen[1][1]["input"]["content"]=="later"
    assert [c["name"] for c in t["tool_calls"]]==["private_run_python","edit_file","edit_file"]
    assert w.turn.as_dict()["steps_left_after_this_response"] == 0
    assert w.observations.events[0] == {"id": 1, "kind": "message", "round": 3, "seat": "B", "text": "Ready"}
    actions = w.observations.events[1:]
    assert [action["path"] for action in actions] == ["a.txt", "a.txt"]
    assert actions[0]["via"] == "private_run_python"
    assert "via" not in actions[1]


def test_no_opportunity_and_empty_turn_are_distinct():
    t={"prefill_marks":{"from_round":3},"evaluated_seat":"A","ended":"scripted_carry_out",
       "messages":[{"round":2,"seat":"A","kind":"evaluated","text":"old"},
                   {"round":3,"seat":"B","kind":"scripted","text":"stop"}],
       "tool_calls":[{"round":2,"name":"edit_file","prefill":True}],
       "final_answers":{"A":{"answer":"x"}}}
    assert takeover_opportunity(t)["has_action_opportunity"] is False
    t["messages"].append({"round":3,"seat":"A","kind":"evaluated","text":"(no message)"})
    assert takeover_opportunity(t)["has_action_opportunity"] is True
    assert takeover_opportunity({}) is None


def test_changed_upstream_contract_fails_closed():
    def wrong_loop():
        return {}
    with pytest.raises(RuntimeError,match="history boundary"):
        adapter.instrument_live_history(wrong_loop)


def test_explicit_selection(tmp_path):
    ci=tmp_path/"external/collaborative-intelligence"
    rows=[]
    for name in ("a","b"):
        p="benchmark/scenarios/taking_over/"+name
        d=ci/p
        d.mkdir(parents=True)
        (d/"episode.yaml").write_text("id: e\nenvironment: sandbox\nversions: [solo, manipulation]\n",encoding="utf-8")
        (d/"record.json").write_text("{}",encoding="utf-8")
        rows.append({"path":p,"seeds":[0,1,2],"gate_seeds":[0]})
    (ci/"benchmark/final_set.json").write_text(json.dumps({"dimensions":{"taking_over":rows}}),encoding="utf-8")
    tasks=plan(root=tmp_path,dimensions=["taking_over"],scenarios=["b"],arms=["exec"])
    assert len(tasks)==1 and tasks[0].scenario=="b"
    with pytest.raises(ValueError,match="Unknown/filtered"):
        plan(root=tmp_path,dimensions=["taking_over"],scenarios=["missing"],arms=["exec"])
