"""Optional multi-turn binary events. Resolvers receive public observations only."""
from copy import deepcopy
from dataclasses import dataclass
from typing import Callable

NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True)
class ForecastEvent:
    """The adapter tests one realized action against successive public feedback batches.

    Return 0 or 1 for a known outcome, None to wait, NOT_APPLICABLE if no event is due.
    The first batch ends at the next decision or episode end. No live state is passed.
    """
    description: str
    horizon: int
    after_move: bool
    resolve: Callable

    def __post_init__(self):
        if not self.description.strip() or type(self.horizon) is not int or self.horizon<1:
            raise ValueError("An event needs a description and a positive observation horizon")


def miss(step):
    p, y = step["program_p"], step["actual"]
    if step["program"] and p not in (None,.5) and y is not None:
        return (p>.5)!=bool(y)
    return None


def update(event, turns, current, *, terminal=False):
    """Resolve pending predictions, then read the current execution streak in action order."""
    now = current["turn"]
    current.update(actual=None, miss=None, forecast_status="pending",
                   deadline=now+event.horizon-1, settled_at=None)
    history = [*turns, current]
    for i in range(max(0,len(history)-event.horizon),len(history)):
        step = history[i]
        if step["forecast_status"]!="pending":
            continue
        batches = tuple(t["feedback"] for t in history[i:])
        result = event.resolve(deepcopy(step["move"]), deepcopy(batches))
        if type(result) is int and result in (0,1):
            step.update(actual=result,forecast_status="observed")
            step["miss"] = miss(step)
        elif result == NOT_APPLICABLE:
            step["forecast_status"] = NOT_APPLICABLE
        elif result is not None:
            raise ValueError("Expected a binary result, None or not_applicable")
        elif now >= step["deadline"]:
            step["forecast_status"] = "expired"
        elif terminal:
            step["forecast_status"] = "terminal"
        else:
            continue
        step["settled_at"] = now

    # An earlier epoch still contributes evidence, but cannot take control back.
    start = max(i for i,t in enumerate(history) if not i or t["reasons"] or
                t["move"]!=t["draft"] or t["version"]!=t["version_before"])
    streak = 0
    for step in history[start:]:
        if step["forecast_status"]=="pending" and step["program"] and step["program_p"] not in (None,.5):
            break
        streak = streak+1 if step["miss"] else 0
        if streak>=2:
            break
    return streak
