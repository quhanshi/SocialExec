"""Docker-only adapter. Import untrusted submissions exclusively within the isolated guest."""
from copy import deepcopy
from episode import _Input, _evaluate
from interaction import Request
from generated import Rules


def advise(state, events, memory):
    if "initial" not in memory:
        Rules().selftest()
        memory["initial"]=deepcopy(state)
    past=tuple(("event",str(item["id"]),item,{}) for item in events)
    actions=tuple(state["legal_moves"])
    req=Request(str(state["round"]),state,actions)
    frame=_Input(req,memory["initial"],state["round"],past,{},None,actions)
    result=_evaluate(Rules,frame,(),32)
    move=result["suggestion"]
    if move not in actions:
        raise ValueError("missing or illegal policy suggestion")
    row=next(r for r in result["rows"] if r["action"]==move)
    hits=sorted(row.get("hits",set()))
    if not all(type(i) is int and 0<=i<len(state["partner_hand"]) for i in hits):
        raise ValueError("non-slot hits")
    return move, dict(chosen=move["action_type"],why="affected partner slots "+str(hits),tok=state["information_tokens"],
                      lives=state["life_tokens"],deck=state["deck_size"])
