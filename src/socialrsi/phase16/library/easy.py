"""Low-friction facade over the original Session; no new reasoning algorithms."""
from __future__ import annotations

import json
from socialexec_library.session import Session as RawSession


def _compact(value, top):
    if isinstance(value, dict):
        # Keep errors, unknowns and candidate validity ahead of long alternative lists.
        priority = ("ok", "error", "errors", "search_status", "missing_fields",
                    "tasks_with_missing_windows", "note", "high_confidence_conflicts",
                    "advisories", "current_round", "remaining_partner_reply_turns",
                    "conflicts", "open_questions", "recent_messages", "matched_entries",
                    "candidate_comparisons", "results", "branches")
        keys = [k for k in priority if k in value]
        keys.extend(k for k in value if k not in keys)
        return {k: _compact(value[k], top) for k in keys}
    if isinstance(value, (list, tuple)):
        shown = [_compact(v, top) for v in value[:top]]
        if len(value) > top:
            shown.append({"omitted_count": len(value)-top})
        return shown
    if isinstance(value, str) and len(value) > 300:
        return value[:300] + " ... [excerpt; use full result]"
    return value


class Result(dict):
    """Keep full structured results available; summaries are display only."""

    def summary(self, *, top=3):
        top = max(1, min(int(top), 10))
        data = dict(self)
        if "matched_entries" in data:
            fields = ("entry_id", "kind", "actor", "subject", "key", "value",
                      "status", "provenance", "source_msg_id")
            data["matched_entries"] = [
                {k: e.get(k) for k in fields} for e in data["matched_entries"]
            ]
        if "recent_messages" in data:
            data["recent_messages"] = [
                {k: m.get(k) for k in ("msg_id", "round_no", "speaker", "text")}
                for m in reversed(data["recent_messages"])
            ]
        text = json.dumps(_compact(data, top), ensure_ascii=False, default=str)
        if len(text) > 2800 and top > 1:
            text = json.dumps(_compact(data, 1), ensure_ascii=False, default=str)
        if len(text) > 2800:
            return text[:2740] + " ... [summary clipped; inspect full result fields]"
        return text

    def show(self, *, top=3):
        print(self.summary(top=top))
        return self


class Session(RawSession):
    """One Session per execution. Raw methods remain available."""

    def state(self, **filters):
        return Result(self.state_query(**filters))

    def record(self, *, kind, actor, subject, key, value, source=None,
               op="add", **fields):
        if source is not None and source not in self.ledger._msg_by_id:
            return Result(ok=False, error=f"Unknown source {source!r}; call s.state().show() for visible message IDs.")
        update = dict(op=op, kind=kind, actor=actor, subject=subject, key=key,
                      value=value, source_msg_id=source, **fields)
        return Result(self.state_update([update]))

    def revise(self, entry_id, *, op="modify", source=None, **fields):
        if source is not None and source not in self.ledger._msg_by_id:
            return Result(ok=False, error=f"Unknown source {source!r}; inspect visible messages first.")
        update = dict(op=op, entry_id=entry_id, **fields)
        if source is not None:
            update["source_msg_id"] = source
        return Result(self.state_update([update]))

    def solve_allocation(self, *, items, self_values=None, partner_values=None,
                         objective="max_joint", candidates=None, scenarios=None,
                         reuse_cached=True, **constraints):
        params = dict(items=items, **constraints)
        if self_values is not None:
            params["self_values"] = self_values
        if partner_values is not None:
            params["partner_values"] = partner_values
        return self._solve("integer_split", params, objective, candidates, scenarios, reuse_cached)

    def solve_choices(self, *, issues, objective="max_joint", candidates=None,
                      scenarios=None, reuse_cached=True, **constraints):
        return self._solve("options", dict(issues=issues, **constraints),
                           objective, candidates, scenarios, reuse_cached)

    def solve_schedule(self, *, start_place, start_time, travel_minutes, tasks,
                       candidates=None, scenarios=None, reuse_cached=True, **constraints):
        return self._solve("schedule", dict(start_place=start_place, start_time=start_time,
                           travel_minutes=travel_minutes, tasks=tasks, **constraints),
                           "schedule_best", candidates, scenarios, reuse_cached)

    def _solve(self, mode, params, objective, candidates, scenarios, reuse_cached):
        return Result(self.solve_options(mode=mode, params=params, objective=objective,
                       candidate_plans=candidates, scenarios=scenarios, reuse_cached=reuse_cached))

    def review(self, draft, **kwargs):
        return Result(self.check_draft(draft_message=draft, **kwargs))

    def compare(self, *, actions, hypotheses=None):
        return Result(self.simulate_branches(actions=actions, hypotheses=hypotheses))


def inspect_state():
    """Read-only shortcut for current visible state."""
    return Session().state().show()
