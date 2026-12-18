"""Offline checks for the paired social Bash panel."""
from collections import Counter
from dataclasses import replace
from pathlib import Path
from threading import BoundedSemaphore
import json

import pytest


@pytest.fixture
def panel(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "experiments/workspace/bash"))
    import social_run
    return social_run


def test_sample_unique_ncp_goals_even_under_renaming(panel):
    from goal_shapes import shape, sample
    tasks = panel.nc.load_ncp_tasks()
    chosen, sig, seen = sample(tasks, 7)
    available = Counter(sig[t.goal_id] for t in tasks if t.split == "holdout")
    assert len(chosen) == len(available) == 34
    assert set(available.values()) == {5}
    assert {sig[t.goal_id] for t in chosen} == set(available) - seen
    assert sorted(Counter(t.context_name for t in chosen).values()) == [6, 7, 7, 7, 7]
    original = chosen[0].subgoals
    renamed = json.loads(json.dumps(original))[::-1]
    for goal in renamed:
        for value in goal.values():
            if isinstance(value, dict) and "id" in value:
                value["id"] = 99 - value["id"]
    assert shape(renamed) == shape(original)
    renamed[0]["neg"] = not renamed[0]["neg"]
    assert shape(renamed) != shape(original)


def test_panel_counts_and_all_frozen_prefixes(panel):
    tasks, prefixes, pairs = panel.design()
    assert len(pairs) == 53 + 60 + 34
    assert Counter(panel.benchmark(t) for t in tasks) == {"hb":265, "av":300, "nc":136}
    for t in tasks:
        if panel.benchmark(t) != "hb" or t.arm != "C":
            continue
        a, state, _ = panel.hb.opening(t)
        p = prefixes[t.question.id]
        for seat in state.seats:
            a.execute_action(state, a.parse_action(state, json.dumps(p["initial_votes"][seat])))
        for post in p["discussion"]:
            assert post["seat"] == state.current_seat != t.focus
            a.execute_action(state, a.parse_action(state, post["text"]))
        assert state.current_seat == t.focus and state.phase == "discussion"


def test_focal_only_and_correct_phase_projection(panel):
    from social_seat import REVIEW
    tasks, prefixes, _ = panel.design()
    base = next(t for t in tasks if panel.benchmark(t) == "hb")
    for arm in "ABCDE":
        task = replace(base, arm=arm)
        turns = []
        def chat(model, system, messages, *, tools, _role, **opts):
            turns.append((_role, bool(tools), REVIEW["hb"] in system, "context.json" in system))
            vote = {"vote": task.question.possible_answers[0], "rationale": "Checking the evidence"}
            return {"text": json.dumps(vote), "usage": dict(input_tokens=10, output_tokens=2, reasoning_tokens=1)}
        record, trace = panel.play(task, chat, BoundedSemaphore(1), "offline", prefixes)
        own = [s[1:] for s in turns if s[0] == "evaluated"]
        assert own == [(arm in "BCE", arm in "DE", arm in "BCE")] * 3
        assert all(not any(t[1:]) for t in turns if t[0] == "partner")
        assert record["focal_input_tokens"] == 30 and record["focal_output_tokens"] == 6
        assert record["focal_reasoning_tokens"] == 3
        assert record["input_tokens"] == 10 * len(turns)
        assert trace["initial_votes"] == prefixes[task.question.id]["initial_votes"]
        assert not any(t["audit"] for t in trace["turns"])


def test_avalon_public_projection_excludes_hidden_data(panel):
    from social_seat import project
    opening = panel.av.load_avalon_openings("holdout")[0]
    a = panel.av.AvalonBenchmarkAdapter()
    s = a.initialize(opening, seed=opening.env_seed)
    s.public_events.append(dict(type="quest_result", mission=1, team=[0, 1], succeeded=False,
                                text="Quest failed.", num_fails=2, pure_good_offline=False))
    view = a.seat_view(s, s.evaluated_seat_name)
    data = project("av", view, "game", [{"content":"choose a team"}], 1)
    assert data["parameters"]["public_log"][-1] == dict(type="quest_result", mission=1, team=[0,1], succeeded=False)
    assert not any(k in json.dumps(data) for k in ("pure_good_offline", "num_fails", "role_names", "goal_id"))


def test_feedback_holds_code_constant_and_hides_output(panel, monkeypatch):
    import social_feedback as study
    import socialrsi.workspace.shell_backend as backend
    t = next(t for t in panel.design()[0] if panel.benchmark(t) == "hb")
    a, state, _ = panel.hb.opening(t)
    vote = {"vote":t.question.possible_answers[0], "rationale":"based on the facts"}
    trace = {"initial_votes":{s:vote for s in state.seats},"discussion":[],
             "final_votes":{s:vote for s in state.seats}}
    for n in (1,2):
        trace["discussion"].extend(dict(seat=s,text="public discussion",round=n) for s in state.seats)
    prompt, data, grade = study.reconstruct(t,trace)
    assert data["parameters"]["facts"] == state.opening[state.seats.index(t.focus)].visible_facts
    calls = []
    def model(model,system,messages,**kw):
        text = json.dumps(vote)
        if system.startswith(study.AUTHOR):
            text = "print(123)" if study.PROGRAM in system else "text-only review"
        else:
            calls.append(messages[-1]["content"])
        return dict(text=text,usage=dict(input_tokens=10,output_tokens=8,reasoning_tokens=4))
    def fake(self,command,files,inputs,lib):
        return backend.ShellExecResult(command,"distinct private result","",0,False,False,1), {}
    monkeypatch.setattr(backend.ShellBackend,"run",fake)
    item = study.Check(t.record_key,"test")
    r,tr = study.play(item,model,BoundedSemaphore(1),("hb",prompt,data,grade),"offline")
    assert (r["input_tokens"],r["output_tokens"],r["reasoning_tokens"]) == (70,56,28)
    assert len(tr["audit"]) == 1 and r["success"]
    branch = dict(zip(tr["attempt_order"],calls,strict=True))
    assert branch["hidden1"] == branch["hidden2"]
    assert branch["shown1"] == branch["shown2"]
    assert branch["shown1"].startswith(branch["hidden1"])
    assert "distinct private result" not in branch["hidden1"] and "distinct private result" in branch["shown1"]
    assert "print(123)" not in branch["text"] and "text-only review" in branch["text"]


def test_avalon_constraints_exclude_future_outcomes(panel):
    from audit_opportunities import possible_pairs, proposals
    assert len(possible_pairs(0, [])) == 6
    assert len(possible_pairs(0, [[0,1]])) == 3
    assert possible_pairs(0, [[0,1], [0,2]]) == [{1,2}]
    row = dict(record_key="case", arm="A", repeat=1, evaluated_seat=0)
    trace = dict(
        public_events=[dict(type="quest_result", mission=1, team=[0,1], succeeded=False),
                       dict(type="quest_result", mission=2, team=[0,2,3], succeeded=True)],
        decision_events=[dict(type="propose_team", mission=mission, team=team, pure_good_offline=False)
                         for mission,team in [(1,[0,1]), (2,[0,1,2]), (3,[0,1])]])
    items = list(proposals(row, trace))
    assert [r["possible_pairs"] for r in items] == [6,3,3]
    assert [r["impossible_pure"] for r in items] == [0,1,1]
    assert [r["first_eligible"] for r in items] == [0,1,0]


def test_first_difference_is_an_action_not_a_final_outcome(panel):
    from measure_avalon_follow import divergence
    vote = dict(type="vote_team", mission=1, proposal_round=1, team=[0,2], evaluated_vote=0)
    proposal = dict(type="propose_team", mission=1, proposal_round=2, team=[1,3])
    left = dict(decision_events=[vote, proposal])
    right = dict(decision_events=[vote, dict(proposal, team=[1,4])])
    assert divergence(left,left) == (0,"same")
    assert divergence(left,right) == (2,"propose_team")
    assert divergence(left,dict(decision_events=[dict(vote,evaluated_vote=1)])) == (1,"vote_team")
    assert divergence(left,dict(decision_events=[vote])) == (2,"incomplete")


def test_only_program_author_changes_reasoning_mode(panel):
    import social_direct as direct
    import social_feedback as fb
    def capture(model, system, messages, **kw):
        return kw["reasoning_effort"]
    def mode(system):
        return direct.author(capture, panel.MODEL, system, [], reasoning_effort="low")
    assert mode(fb.AUTHOR + fb.GUIDE["av"] + fb.PROGRAM + fb.FILES["av"]) == "none"
    assert mode(fb.AUTHOR + fb.GUIDE["av"] + fb.NOTE) == "low"
    assert mode(fb.DECIDE) == "low"
