"""Public information, indexing and branch-separation tests for the reference studies."""
from itertools import combinations
from pathlib import Path
import json
import pytest


@pytest.fixture
def refs(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"experiments/workspace/bash"))
    import reference_avalon, reference_hidden, reference_ncp
    return reference_avalon,reference_hidden,reference_ncp


def test_avalon_no_knowledge_and_public_constraints(refs):
    av,_,_=refs
    assert len(av.analyze(0,[])["full"])==6
    fail=dict(type="quest_result",team=[0,1],succeeded=False)
    good=dict(type="quest_result",team=[0,2],succeeded=True)
    a=av.analyze(0,[fail,good])
    assert len(a["hard"])==len(a["votes"])==3 and len(a["full"])==2
    assert all(1 not in team for team in a["hard"])
    assert all(2 in team for team in a["full"])


def test_informed_players_fit_without_observing_ordinary_votes(refs):
    av,_,_=refs
    for evil in combinations(range(1,5),2):
        clean=sorted(set(range(5))-set(evil))
        merlin=clean[1]
        for outsider in (0,1):
            events=[]
            for team in combinations(range(5),2):
                dirty=bool(set(evil).intersection(team))
                votes=[int(dirty) if p in evil else int(not dirty) if p==merlin else outsider
                       for p in range(5)]
                events.append(dict(type="team_vote_result",team=team,votes=votes))
            assert av.analyze(0,events)["votes"]==[clean]


def test_merlin_must_be_the_same_voter_throughout(refs):
    av,_,_=refs
    log=[dict(type="quest_result",team=[0,x],succeeded=False) for x in (1,2)]
    for votes in ([0,1,1,0,1],[0,1,1,1,0]):
        log.append(dict(type="team_vote_result",team=[0,1],votes=votes))
    outcome=av.analyze(0,log)
    assert outcome["hard"]==[[0,3,4]]
    assert not outcome["votes"] and not outcome["full"]


def test_peer_can_only_disclose_from_own_sheet(refs):
    _,hb,_=refs
    public=hb.request(["Common fact.","Focal record."])
    response=hb.disclose(["Common  fact.","Other fact."], public)
    assert "Other fact." in response and "Common" not in response and "Focal" not in response
    assert "Other fact." not in public
    events=[dict(id=1,speaker="Jo",text="Fact 1: bridge closed."),dict(id=2,speaker="Ke",text="Fact 1: tunnel open.")]
    result=hb.analyze(["Common fact."],events,"Me")
    assert result["citations"]==[dict(number=1,people=["Jo","Ke"])]
    assert all(row["quote"] in events[row["source"]-1]["text"] for row in result["examples"])


def test_ncp_witnesses_leave_before_a_change(refs):
    _,_,nc=refs
    task="""We all start in the hall; visible.
People: The LLM (You), Jo, Kai
Objects: key
Containers: bag, box
Rooms: hall, side room
All are simultaneously true:
Kai believes that Jo believes the key is in the box
Jo believes the key is in the bag
The key is in the bag
Here are some tips"""
    actions=nc.plan(task)
    assert [a["action"] for a in actions]==["move_object_container","enter_room","move_object_container"]
    assert actions[1]["args"]==dict(person="Kai",room="side room")
    assert actions[0]["args"]["container"]=="box" and actions[2]["args"]["container"]=="bag"
    assert nc.plan(task,max_nodes=0) is None


def test_av_live_feedback_does_not_supply_roles_or_private_results(refs):
    from upper_live import Player
    from types import SimpleNamespace
    public=dict(evaluated_seat_id=0,public_log=[],secret="FORBIDDEN")
    sent=[]
    def chat(model,system,messages,**kw):
        sent.append(system)
        return dict(text="{}",usage=dict(input_tokens=1,output_tokens=1,reasoning_tokens=0))
    for arm in ("method","result"):
        p=Player(view=lambda:SimpleNamespace(extra_visible=public),call_model=chat,arm=arm)
        p.respond(system="task",messages=[],phase="team_selection",round_no=1)
    assert sent[1].startswith(sent[0]) and "Computed" in sent[1] and "Computed" not in sent[0]
    assert all("FORBIDDEN" not in text for text in sent)
