"""Runs only in the isolated policy container. Inputs contain this seat's own observations."""
from episode import _Input, _evaluate
from interaction import Request
from generated import Rules


def compute(opening, obs):
    state = obs["state"]
    seq = state["round"]
    if "legal_moves" in state:
        actions = space = tuple(state["legal_moves"])
    elif "round_history" in state:
        actions = space = ({"action": 0}, {"action": 1})
    else:
        actions = None
        space = {"total_chip_pool":state["total_chip_pool"], "can_accept":state["can_accept"]}
    past = tuple(("event",str(e.get("id", e.get("round"))),e,{}) for e in obs["history"])
    frame = _Input(Request(str(seq),state,space), opening,seq,past,{},None,actions)
    report = _evaluate(Rules,frame,(),32)
    return report["suggestion"]
