"""Guest only. Compare a proposed play to a frozen, already legal non-play."""
from episode import _Input, _evaluate, Question
from interaction import Request
from risk_candidate import Risk
from frozen import advise as default
from math import isfinite

trace=[]
q=Question("success","self","immediate",(0,1),True)


def advise(state,events,memory):
    action,hint=default(state,events,memory)
    if not trace:
        Risk().selftest()
    if action["action_type"]=="PLAY":
        trace.append([action,None,None])
        return action,hint
    options=tuple(a for a in state["legal_moves"] if a["action_type"]=="PLAY")
    history=tuple(("event",str(e["id"]),e,{}) for e in events)
    view=dict(state,alternative=action)
    data=_Input(Request(str(state["round"]),view,state["legal_moves"]),memory["initial"],
                state["round"],history,{"success":()},None,options)
    result=_evaluate(Risk,data,(q,),32)
    for row in result["rows"]:
        if row["predictions"]["success"] is None or not isfinite(row["values"]["success"]):
            raise ValueError("missing play probabilities or values")
    move=result["suggestion"]
    if move is None:
        trace.append([action,None,None])
        return action,hint
    row=next(r for r in result["rows"] if r["action"]==move)
    trace.append([action,row["predictions"]["success"][1],row["values"]["success"]])
    return move,dict(chosen="PLAY",why="expected value",tok=state["information_tokens"],
                     deck=state["deck_size"],lives=state["life_tokens"])
