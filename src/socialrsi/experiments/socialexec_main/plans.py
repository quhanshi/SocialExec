"""Conditional commitments. A signal can pause delegation but cannot choose a move."""
from copy import deepcopy
import operator

from .native import dump
from socialrsi.workspace.policy_file import FileError

OPS = {"equals": operator.eq, "at_least": operator.ge, "at_most": operator.le, "not_equals": operator.ne}


def condition(spec, view, *, legacy=False):
    if not isinstance(spec, dict) or not isinstance(spec.get("field"), str):
        return None
    matches = [key for key in OPS if key in spec]
    if len(matches) != 1:
        return None
    value = view
    path = spec["field"].split(".")
    if not legacy and path[0] not in view:
        if path[:2] == ["c", "view"]:
            path = path[2:]
        elif path[0] in ("visible", "view", "state"):
            path = path[1:]
    if not path:
        return None
    try:
        for part in path:
            if not legacy and isinstance(value, list) and not part.isdecimal():
                return None
            value = value[int(part)] if isinstance(value, list) else value[part]
        return OPS[matches[0]](value, spec[matches[0]])
    except (KeyError, IndexError, ValueError, TypeError):
        return None


def validate(plan):
    if plan is None:
        return
    required = {"goal", "basis", "target", "trigger", "cancel", "acceptable", "deadline"}
    if (not isinstance(plan, dict) or not required.issubset(plan)
            or not all(plan[k] for k in ("goal","basis","trigger"))
            or type(plan["deadline"]) is not int or not 1 <= plan["deadline"] <= 100
            or not isinstance(plan["acceptable"], list) or not plan["acceptable"]
            or not all(isinstance(m, dict) for m in plan["acceptable"])
            or type(plan.get("review_in", 1)) is not int
            or not 1 <= plan.get("review_in", 1) <= plan["deadline"]
            or len(dump(plan).encode()) > 1800):
        raise FileError("Invalid optional plan. Include all fields and future native moves or omit plan.")


class Plans:
    def __init__(self, project, *, legacy=False):
        self.project = project
        self.legacy = legacy
        self.active = {}
        self.signals = {}
        self.archive = []
        self.outcomes = []
        self.resolved = []

    def check(self, turn, view):
        pending, due = [], []
        waiting = []
        self.resolved = []
        for origin, spec, horizon in self.outcomes:
            result = condition(spec, view)
            if result is True or turn >= horizon:
                self.resolved.append(dict(id=origin, goal_reached=result, observed_at=turn))
            else:
                waiting.append((origin, spec, horizon))
        self.outcomes = waiting
        for origin, plan in self.active.items():
            age = turn - origin
            trigger = condition(plan["trigger"], view, legacy=self.legacy)
            cancel = condition(plan["cancel"], view, legacy=self.legacy)
            self.signals[origin] = dict(trigger=trigger, cancel=cancel, lost=bool(plan.get("lost")))
            reasons = []
            if trigger is True:
                reasons.append("trigger")
            if cancel is True:
                reasons.append("cancel_signal")
            if age >= plan["deadline"]:
                reasons.append("last_chance")
            unknown = trigger is None or bool(plan["cancel"]) and cancel is None or plan.get("lost")
            if not self.legacy and plan.get("lost"):
                reasons.append("target_unavailable")
            if (age == plan.get("review_in") or unknown and age >= plan.get("review_in", 1)):
                reasons.append("review")
            if reasons:
                due.append(origin)
            pending.append({**plan, "id": origin, "left_including_now": plan["deadline"]-age+1,
                            "trigger_now": trigger, "cancel_now": cancel, "signals": reasons})
        return pending, due

    def advance(self, step):
        """Match only future actions. Never infer goal success from action agreement."""
        turn = step["turn"]
        if self.resolved:
            step["plan_outcomes"] = self.resolved
        completed = set(step.get("completed_plans", []))
        cancelled = set(step.get("cancel_plans", []))
        records = []
        for origin, plan in list(self.active.items()):
            matched = step["move"] in plan["acceptable"]
            signal = self.signals.get(origin, {})
            applicable = (signal.get("trigger") is True and
                          (not plan.get("cancel") or signal.get("cancel") is False) and not signal.get("lost"))
            fulfilled = matched and (self.legacy or applicable)
            status = ("cancelled" if origin in cancelled else "declared" if origin in completed else
                      "matched" if fulfilled else "expired" if turn-origin >= plan["deadline"] else None)
            if not self.legacy:
                step.setdefault("plan_checks", []).append(dict(id=origin, **signal, matched=matched, status=status))
            if status:
                record = dict(id=origin, turn=turn, status=status, matched=matched,
                              move=step["move"], goal_reached=None)
                if not self.legacy and status in ("matched", "declared") and plan.get("goal_test"):
                    self.outcomes.append((origin, plan["goal_test"], origin + plan["deadline"] + 1))
                self.archive.append(record)
                records.append(record)
                del self.active[origin]
                self.signals.pop(origin, None)
        if step.get("plan"):
            self.active[turn] = deepcopy(step["plan"])
        for plan in self.active.values():
            self.project(plan, step["feedback"])
        step["plan_results"] = records

    def terminal(self, step):
        if not self.legacy:
            step["unresolved_plans"] = sorted(self.active)
            step["pending_outcomes"] = [origin for origin, _, _ in self.outcomes]
