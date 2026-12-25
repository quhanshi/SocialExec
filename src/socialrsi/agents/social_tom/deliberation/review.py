"""A draft may be changed only on a signalled, evidence-citing review.

The citation test is syntactic. It does not certify that a quote implies the
new choice. The original, legal action remains available after any bad answer.
"""
from copy import copy, deepcopy
from socialrsi.workspace.hanabi_faces import visible_move
import json

from socialrsi.agents.social_tom.review import sensitivity
from socialrsi.agents.tool_loop import UnknownUsageError


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def initial_review(action, used_fallback, table, due, adapter=None):
    audit = dict(mode="grounded", shown=False, changed=False, triggers=[], sensitivity={})
    if action is None or used_fallback:
        audit.update(status="no_valid_draft")
        return audit
    draft = deepcopy(visible_move(adapter, action.payload))
    evidence = sensitivity(table, draft)
    signals = [k for k in ("disagreement", "outside_table", "mix") if k in evidence]
    if due:
        signals.append("feedback")
    audit.update(draft=draft, sensitivity=evidence, triggers=signals)
    return audit


def parse_checked(raw, adapter, state, seat, draft, sources, reject):
    """Return an independently parsed action and a non-explanatory supporting quote."""
    try:
        obj = json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        return None, None, "invalid"
    if not isinstance(obj, dict):
        return None, None, "invalid"
    support = obj.pop("evidence", None)
    if obj == draft:
        return None, None, "kept"
    if not isinstance(support, str) or not 8 <= len(support.strip()) <= 180:
        return None, None, "no_citation"
    if not any(support.strip() in item for item in sources):
        return None, None, "unmatched_citation"
    try:
        proposal, _, _ = adapter.parse_action(copy(state), seat, compact(obj))
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None, None, "invalid"
    if proposal is None or visible_move(adapter, proposal.payload) != obj:
        return None, None, "invalid"
    if reject and reject(obj):
        return None, None, "infeasible_change"
    return proposal, support.strip(), "accepted"


def verify(*, audit, adapter, state, seat, system, messages, action, text, call_model, model,
           effort, meter, tag, facts="", reject=None):
    note = (
        "This is a private verification pass. Keep the exact draft unless a concrete fact invalidates its "
        "premise or a quantified comparison shows a material advantage. Check the exact indices, signs and "
        "current constraints. Estimates in programs are hypotheses; do not blindly defer to a recommendation. "
        "Do not reverse a sound choice just to explore. Reply with the draft JSON unchanged, or with the "
        "corrected native action plus one extra field \"evidence\": a verbatim 8-180 character excerpt from "
        "this turn's observation or computed evidence supporting the correction. No rationale or other fields."
    )
    if facts:
        note += "\nCheck data: " + facts
    pending = [*messages, {"role":"assistant", "content":compact(audit["draft"])}, {"role":"user","content":note}]
    private_system = (system + "\nPrivate consistency check. For this check only, the action object can also "
                      "carry a short evidence field. This field is never sent to the game.")
    cap = meter.next_max_tokens(private_system, pending)
    remaining = meter.remaining_tokens()
    if remaining is not None and cap is not None:
        size = len(json.dumps([private_system, pending, None], ensure_ascii=False).encode()) + 32 + 12 * len(pending)
        cap = min(cap, remaining - size)
    if not cap or cap <= 32:
        return action, text, {**audit,"status":"budget"}
    result = call_model(model, private_system, pending, tools=None, reasoning_effort=effort,
                        max_tokens=cap, _role="evaluated", tag=tag)
    record = meter.record_response(stage="decision_review", raw_resp=result, tag=tag)
    record.update(requested_max_tokens=cap, requested_effort=effort)
    if remaining is not None and (meter.total_tokens > meter.policy.max_total_tokens_per_turn or
                                  not (record["input_tokens"] + record["output_tokens"])):
        raise UnknownUsageError("Invalid usage on a bounded review")
    audit.update(shown=True, instruction=note)
    if result.get("finish_reason") == "length" or result.get("tool_calls"):
        return action, text, {**audit, "status":"incomplete"}
    sources = [m["content"] for m in messages if m.get("role")=="user" and isinstance(m.get("content"),str)]
    if audit["sensitivity"]:
        sources.append(compact(audit["sensitivity"]))
    change, quote, status = parse_checked(result.get("text"),adapter,state,seat,audit["draft"],sources,reject)
    audit.update(status=status)
    if change is None:
        return action, text, audit
    audit.update(changed=True, evidence=quote)
    return change, compact(visible_move(adapter, change.payload)), audit
