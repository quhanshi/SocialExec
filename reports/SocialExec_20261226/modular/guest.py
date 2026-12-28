"""Docker guest only. No score, world, future event or unseen card is available here."""
from copy import deepcopy
from math import isfinite
from episode import _Input, _evaluate, Question
from interaction import Request
from component_engine import bind, ranked
from candidate import Candidate
from frozen import advise as base
from mode import structured

IDENTITIES = tuple((c,r) for c in "RYGWB" for r in range(5))
QUESTION = Question("identity","self","on discard",IDENTITIES,True)
Rule = bind(Candidate,QUESTION) if structured else Candidate
trace = []


def context(state, actions):
    # No program access to case IDs, score, hidden identities, or the actual discard pile update.
    from episode import Context
    return Context("discard",state["round"],deepcopy(state),deepcopy(actions),(),{})


def compare(state):
    actions = tuple(a for a in state["legal_moves"] if a["action_type"]=="DISCARD")
    if not actions:
        raise ValueError("no discard opportunity")
    if not structured:
        action = Candidate().choose(context(state,actions),deepcopy(actions))
        if action not in actions:
            raise ValueError("not a discard")
        return action, None
    req = Request("discard",state,actions)
    frame = _Input(req,state,state["round"],(),{"identity":()},None,actions)
    report = _evaluate(Rule,frame,(QUESTION,),len(actions))
    pick = report["suggestion"]
    chosen = None
    for row in ranked(report["rows"],"identity"):
        if row["rank"] is None:
            raise ValueError("incomplete comparison")
        if row["action"]==pick:
            if row["rank"]!=1:
                raise ValueError("did not use the computed scores")
            dist = row["predictions"]["identity"]
            chosen = [dist[x] for x in IDENTITIES]
    if chosen is None:
        raise ValueError("no selection")
    return pick, chosen


def advise(state, events, memory):
    original,evidence = base(state,events,memory)
    if original["action_type"]!="DISCARD":
        trace.append([original,None])
        return original,evidence
    action,dist = compare(deepcopy(state))
    trace.append([original,dist])
    return action,dict(chosen="DISCARD",why="candidate comparison",tok=state["information_tokens"],
                       lives=state["life_tokens"],deck=state["deck_size"])
