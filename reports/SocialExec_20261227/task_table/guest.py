"""Isolated guest only. Run the whole policy with unrestricted choice among legal actions."""
from copy import deepcopy
from episode import _Input, _evaluate
from interaction import Request
from generated import Rules
import fallback_hook

usage = []


def advise(state, events, memory):
    if "initial" not in memory:
        memory["initial"] = deepcopy(state)
        Rules().selftest()
    actions = tuple(state["legal_moves"])
    past = tuple(("event", str(e["id"]), e, {}) for e in events)
    req = Request(str(state["round"]), state, actions)
    frame = _Input(req, memory["initial"], state["round"], past, {}, None, actions)
    fallback_hook.calls.clear()
    report = _evaluate(Rules, frame, (), 32)
    move = report["suggestion"]
    if move not in actions:
        raise ValueError("missing or illegal policy decision")
    usage.append(fallback_hook.calls.copy())
    return move, dict(chosen=move["action_type"], why="unrestricted program",
                      tok=state["information_tokens"], lives=state["life_tokens"], deck=state["deck_size"])
