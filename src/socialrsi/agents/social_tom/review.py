"""Opt-in R15 controls. Private evidence only, with final authority retained by the model."""
from __future__ import annotations

from copy import copy, deepcopy
from socialrsi.workspace.hanabi_faces import visible_move
from dataclasses import dataclass
import json
from math import fsum

from socialrsi.agents.tool_loop import UnknownUsageError


@dataclass(frozen=True)
class ReviewOptions:
    """Independent of the published legacy arms. Freeze these switches in every study."""

    mode: str = "challenge"
    adaptation: bool = True
    ct_preview: str = "nearest"
    hanabi_evidence: bool = True

    def __post_init__(self):
        from socialrsi.workspace.ct_offers import PREVIEW_VARIANTS

        if self.mode not in ("off", "neutral", "challenge", "conditional"):
            raise ValueError("Unknown review mode")
        if self.ct_preview not in PREVIEW_VARIANTS:
            raise ValueError("Unknown CT preview variant")
        if type(self.adaptation) is not bool or type(self.hanabi_evidence) is not bool:
            raise ValueError("Expected boolean evidence switches")


class SeatHistory:
    """Past structured seat observations for all four controls, including Text.

    The native prompt already carries public moves. Encode older fields as deltas
    from the current view. The only growing list (RHS history) is a public prefix.
    """
    def __init__(self, benchmark, seat):
        self.benchmark = benchmark
        self.seat = seat
        self._views = []
        self._moves = []

    def observe(self, projection):
        c = projection["context"]
        n = c["round"]
        moves = projection["public_moves"]
        if c["seat"] != self.seat or (self._views and n <= self._views[-1][0]):
            raise ValueError("Expected a later observation for this seat")
        if moves[:len(self._moves)] != self._moves:
            raise ValueError("The public prefix changed")
        values = deepcopy(projection["parameters"])
        if self.benchmark == "rhs" and values.pop("round_history") != moves:
            raise ValueError("Invalid RHS history")
        self._views.append((n, len(moves), values))
        self._moves = deepcopy(moves)

    def begin(self, messages, adapter, state, seat, step):
        if (adapter.name, seat) != (self.benchmark, self.seat):
            raise ValueError("Control benchmark or seat mismatch")
        proj = adapter.shell_projection(state, seat, step)
        self.observe({**proj, "public_moves": adapter.workspace_moves(state, seat)})
        if len(self._views) == 1:
            return messages
        current = self._views[-1][2]
        past = [[n, pos, {k: v for k, v in view.items() if k not in current or current[k] != v}]
                for n, pos, view in self._views[:-1]]
        line = ("\n\nEarlier seat observations [decision, number of preceding public moves, "
                "fields differing from now]. Use only the public history up to each cursor: "
                + json.dumps(past, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
        last = messages[-1]
        return [*messages[:-1], {**last, "content": last["content"] + line}]


def prime_history(agent, prior_views):
    """Prime a fresh R15 agent with projected observations. Never inherit old private work."""
    if not getattr(agent, "seat_history", None) or agent.seat_history._views:
        raise ValueError("Expected a fresh R15 control")
    for past in prior_views:
        agent.seat_history.observe(past)
        if getattr(agent, "with_trials", False):
            agent.workspace.begin_turn(**deepcopy(past))


def _mean(row):
    return fsum(p * value for _, p, value in row["responses"]) / fsum(p for _, p, _ in row["responses"])


def sensitivity(table, draft):
    """Find the smallest one-sided probability shift to a tie within the model's stated scenarios.

    In simultaneous play both actions must be evaluated under the same altered distribution.
    In sequential play perturb one candidate's conditional distribution at a time.
    """
    if not table:
        return {}
    rows = table["rows"]
    own = next((r for r in rows if r["action"] == draft), None)
    if own is None:
        return {"outside_table": True}
    other = [r for r in rows if r is not own]
    best = max(other, key=_mean)
    summary = {"draft_value": _mean(own), "alternative": best["action"], "alternative_value": _mean(best)}
    if _mean(best) > _mean(own):
        return {**summary, "disagreement": True}

    def flips():
        for r in other:
            gap = _mean(own) - _mean(r)
            if table["benchmark"] == "rhs":
                different = {k: v for k, _, v in r["responses"]}
                scenarios = (("shared", k, v - different[k]) for k, _, v in own["responses"] if k in different)
            else:
                scenarios = [("draft", k, v - _mean(r)) for k, _, v in own["responses"]]
                scenarios += [("other", k, _mean(own) - v) for k, _, v in r["responses"]]
            for side, reply, stressed in scenarios:
                if stressed < 0:
                    yield {"mix": gap / (gap - stressed), "side": side, "reply": reply,
                           "alternative": r["action"], "alternative_value": _mean(r)}
    point = min(flips(), key=lambda f: f["mix"], default=None)
    return {**summary, **(point or {})}


def review_once(*, options, adapter, state, seat, system, messages, action, text, used_fallback,
                call_model, model, effort, meter, tag, table=None, due=False):
    """One optional read-only follow-up. Never discard a legal draft on malformed revision."""
    audit = {"mode": options.mode, "shown": False, "changed": None}
    if action is None or used_fallback:
        return action, text, {**audit, "status": "no_valid_draft"}
    draft = deepcopy(visible_move(adapter, action.payload))
    audit["draft"] = draft
    evidence = sensitivity(table, draft)
    audit["sensitivity"] = evidence
    risks = [key for key in ("outside_table", "disagreement", "mix") if key in evidence]
    if due:
        risks.append("feedback")
    audit["triggers"] = risks
    if options.mode == "off" or (options.mode == "conditional" and not risks):
        return action, text, {**audit, "status": "disabled" if options.mode == "off" else "not_triggered"}

    note = "This legal choice is still private. "
    if options.mode == "neutral":
        note += "Take one last look at the decision."
    else:
        note += ("Compare it with one materially different legal alternative. Which response or uncertain "
                 "assumption could reverse the choice? Check it against the public history. Distinguish "
                 "guaranteed outcomes from conditional ones. A computed ranking may rely on a wrong assumption.")
        if evidence:
            note += " Your latest comparison, using your estimates: " + json.dumps(evidence, separators=(",", ":"))
            if "mix" in evidence:
                note += (" Here mix means the weight on a point mass at reply needed to tie, keeping the rest "
                         "of that distribution proportional. Shared means both simultaneous choices.")
        if due:
            note += " Check whether the latest revealed evidence undermines the rule you used."
    note += (" Keep the draft unless the evidence favors changing it. Return exactly one legal JSON object "
             "in the original action format. Do not output a bare number, label or explanation.")
    if adapter.name == "rhs":
        note += ' Return {"action":0} or {"action":1}.'
    pending = [*messages, {"role": "assistant", "content": json.dumps(draft, separators=(",", ":"))},
               {"role": "user", "content": note}]
    cap = meter.next_max_tokens(system, pending)
    remaining = meter.remaining_tokens()
    if remaining is not None and cap is not None:
        # Use the same conservative prompt allowance as the strict private tool loop.
        size = len(json.dumps([system, pending, None], ensure_ascii=False).encode()) + 32 + 12 * len(pending)
        cap = min(cap, remaining - size)
    if cap is None or cap <= 32:
        return action, text, {**audit, "status": "budget"}
    response = call_model(model, system, pending, tools=None, reasoning_effort=effort,
                          max_tokens=cap, _role="evaluated", tag=tag)
    audit.update(shown=True, instruction=note)
    record = meter.record_response(stage="decision_review", raw_resp=response, tag=tag)
    record.update(requested_effort=effort, requested_max_tokens=cap)
    if remaining is not None and (meter.total_tokens > meter.policy.max_total_tokens_per_turn
                                  or not (record["input_tokens"] + record["output_tokens"])):
        raise UnknownUsageError("Invalid usage on a bounded review")
    suggestion = str(response.get("text") or "")
    if response.get("finish_reason") == "length" or response.get("tool_calls"):
        return action, text, {**audit, "status": "incomplete", "changed": False}
    final, _, _ = adapter.parse_action(copy(state), seat, suggestion)
    if final is None:
        return action, text, {**audit, "status": "invalid", "changed": False}
    return final, suggestion, {**audit, "status": "accepted", "changed": visible_move(adapter, final.payload) != draft}
