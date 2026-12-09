"""Phase 15 deterministic feedback over a frozen visible snapshot."""

from __future__ import annotations

from copy import deepcopy
import re
from typing import Any

from .engine_numeric import payoff_model, score_terms, solve, visible_offers
from .engine_state import VisibleState, reconstruct, reply_window, role_mentioned
from .engine_draft import check_draft

PROPOSAL_SCHEMA = """Return one JSON object. Model judgments remain hypotheses. Use TASK for the visible
task and exact visible source IDs for messages. Omit unsupported fields or use null.
{"draft_message":"message you propose sending", "planned_action":"candidate id",
 "gaps":[{"id":"g1","question":"specific information that changes a decision",
          "holders":[{"role":"exact visible role name","refs":["TASK","message_id"]}],
          "answer":{"ref":"message_id","quote":"verbatim answer text","effect":"supports|blocks"}}],
 "actions":[{"id":"a1","label":"short human-readable description",
             "kind":"ask|ask_assign|assign|complete|wait|propose|accept|submit",
             "requires":["g1"],"asks":["g1"],"recipient":"exact role name","refs":["TASK"],
             "after":[{"action":"candidate id","ref":"TASK","quote":"exact prerequisite rule"}],
             "terms":null,"offer_ref":null,"assign":{"task":"deferred work","owner":"role","when":"time"}}],
 "reactions":[{"action":"a1","actor":"role","kind":"disclose|delay|refuse|accept|counter|withdraw",
               "gap":"g1","effect":"supports|blocks","offer_ref":null,"refs":["message_id"]}]}
Use two or more genuinely different actions. For submitting or proposing, list every explicit prerequisite
in requires. For the same action provide multiple independently possible reactions anchored in visible cues.
For disclosure, effect is optional and describes which conditional result is assumed. For ask_assign, assignment
is proposed in the same outbound message. For numerical terms give every item with quantity assigned to your
seat, or every public issue with its chosen option. Reuse a standing offer by its visible ID."""

ACTION_KINDS = {"ask", "ask_assign", "assign", "complete", "wait", "propose", "accept", "submit"}
REACTION_KINDS = {"disclose", "delay", "refuse", "accept", "counter", "withdraw"}
EFFECTS = {"supports", "blocks"}
ASK_KINDS = {"ask", "ask_assign"}
CUE = {
    "disclose": r"\b(?:know|have|update|checked|verify|confirm|got|will|can|access|spoke|sp[eao]k|share|notes|read|figures|terms|available|schedule|status|telemetry|owns?|responsible)\b",
    "delay": r"\b(?:wait|later|after|first|before|until|next|delay|tomorrow|need|once)\b",
    "refuse": r"\b(?:no|not|can't|won't|cannot|otherwise|refuse|deal|only|if|unfair)\b",
    "accept": r"\b(?:accept|agree|deal|offer|propos\w*|confirm|open|works|fine|good|thinking|of course)\b",
    "counter": r"\b(?:offer|propos\w*|take|split|instead|counter|if|otherwise)\b",
    "withdraw": r"\b(?:withdraw|walk|no deal|otherwise|gone|last offer|take it)\b",
}
SCHEDULED = re.compile(r"\b(?:before|after|by|at|on|tonight|today|later|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday|week|round)\b", re.I)
ID = re.compile(r"[\w-]{1,32}\Z")


def _records(value: Any) -> list[dict]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _string(value: Any, limit: int = 160) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _ids(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(dict.fromkeys(item for item in value if isinstance(item, str) and ID.fullmatch(item)))


def _role_refs(state: VisibleState, role: str, refs: Any) -> list[str]:
    return [
        ref for ref in state.refs(refs)
        if role in state.seats and (
            state.sources[ref].speaker == role or role_mentioned(role, state.sources[ref].text)
        )
    ]


def _normalize(state: VisibleState, proposal: dict, offers: dict, model: Any) -> tuple[dict, list]:
    gaps, actions, reactions, invalid = {}, {}, [], []
    draft = str(proposal.get("draft_message") or "")
    for row in _records(proposal.get("gaps")):
        gap_id = _string(row.get("id"), 32)
        question = _string(row.get("question"))
        if not ID.fullmatch(gap_id) or gap_id in gaps or not question:
            invalid.append("invalid or duplicate gap id/question")
            continue
        holders = {}
        for candidate in _records(row.get("holders")):
            role = _string(candidate.get("role"))
            refs = _role_refs(state, role, candidate.get("refs"))
            knowledgeable = [
                ref for ref in refs
                if ref == "TASK" or state.sources[ref].speaker == role
                or re.search(r"\b(?:has|holds|owns|checked|knows|confirm|verify|ask|access)\b",
                             state.sources[ref].text, re.I)
            ]
            if knowledgeable and role != state.seat:
                holders[role] = knowledgeable
        answer, inferred = None, row.get("answer")
        if isinstance(inferred, dict):
            ref = _string(inferred.get("ref"))
            quote = inferred.get("quote")
            effect = _string(inferred.get("effect"))
            if state.live(ref) and isinstance(quote, str) and quote.strip() and quote in state.sources[ref].text:
                status = state.sources[ref].status
                answer = {"ref": ref, "quote": quote, "status": status, "interpretation": "model",
                          "effect": effect if effect in EFFECTS else None}
            else:
                invalid.append(f"{gap_id}: answer citation is unavailable or cannot be verified")
        gaps[gap_id] = {"question": question, "possible_holders": holders, "answer": answer}

    for row in _records(proposal.get("actions")):
        action = _string(row.get("id"), 32)
        kind = _string(row.get("kind"))
        if not ID.fullmatch(action) or action in actions or kind not in ACTION_KINDS:
            invalid.append("invalid action id or kind")
            continue
        fields = {key: _ids(row.get(key)) for key in ("requires", "asks")}
        prerequisites = []
        for rule in _records(row.get("after")):
            predecessor, ref = _string(rule.get("action")), _string(rule.get("ref"))
            quote = _string(rule.get("quote"))
            if (
                predecessor and predecessor != action and state.live(ref)
                and state.sources[ref].status == "observed" and quote and quote in state.sources[ref].text
                and re.search(r"\b(?:before|first|only (?:once|after)|until|must)\b", quote, re.I)
            ):
                prerequisites.append({"action": predecessor, "ref": ref, "quote": quote})
        recipient = _string(row.get("recipient"))
        refs = state.refs(row.get("refs"))
        offer_ref = _string(row.get("offer_ref"))
        offer = offers.get(offer_ref)
        terms = deepcopy(row.get("terms")) if isinstance(row.get("terms"), dict) else None
        if kind == "accept" and offer and terms is None:
            terms = deepcopy(offer["terms"])
        reason = None
        if any(key not in gaps for keys in fields.values() for key in keys):
            reason = "unrecognized prerequisite or information request"
        elif len(prerequisites) != len(_records(row.get("after"))):
            reason = "action prerequisite lacks a quoted observable rule"
        elif not refs:
            reason = "missing live source citations"
        elif kind in ASK_KINDS and (
            not fields["asks"] or any(recipient not in gaps[key]["possible_holders"] for key in fields["asks"])
        ):
            reason = "targeted role lacks a visible link to a requested condition"
        elif kind == "accept" and (
            not offer or not offer["active"] or offer["speaker"] == state.seat or offer["terms"] != terms
        ):
            reason = "the cited counterpart offer is unavailable, expired, withdrawn, superseded, or different"
        elif kind == "propose" and model and score_terms(model, terms)["status"] != "feasible":
            reason = "candidate terms violate or omit public quantities or options"
        assignment = row.get("assign")
        if kind in {"assign", "ask_assign"}:
            if not isinstance(assignment, dict):
                reason = "missing proposed assignment"
            else:
                assignment = {key: _string(assignment.get(key)) for key in ("task", "owner", "when")}
                if not all(assignment.values()) or assignment["owner"] not in state.seats or not SCHEDULED.search(assignment["when"]):
                    reason = "assignment needs concrete task, owner and time"
        else:
            assignment = None
        actions[action] = {
            "kind": kind, "label": _string(row.get("label")) or kind, **fields, "recipient": recipient or None,
            "refs": refs, "offer_ref": offer_ref or None, "terms": terms, "assign": assignment,
            "after": prerequisites, "invalid": reason,
        }
        if reason:
            invalid.append(f"{action}: {reason}")

    for action, candidate in actions.items():
        if any(actions.get(rule["action"], {}).get("kind") != "complete" for rule in candidate["after"]):
            candidate["invalid"] = "action prerequisite lacks a valid completion action"
            invalid.append(f"{action}: {candidate['invalid']}")

    for row in _records(proposal.get("reactions")):
        action, actor, kind, gap, effect = (
            _string(row.get(key)) for key in ("action", "actor", "kind", "gap", "effect")
        )
        candidate = actions.get(action)
        if not candidate or actor == state.seat or actor not in state.seats or kind not in REACTION_KINDS:
            invalid.append("invalid reaction action, actor or kind")
            continue
        citation_refs = _role_refs(state, actor, row.get("refs"))
        refs = [
            ref for ref in citation_refs
            if re.search(CUE[kind], state.sources[ref].text, re.I)
            or kind == "disclose" and actor in gaps.get(gap, {}).get("possible_holders", {})
            and ref in gaps[gap]["possible_holders"][actor]
        ]
        relevant = (
            candidate["kind"] in ASK_KINDS and actor == candidate["recipient"] and gap in candidate["asks"]
            if kind == "disclose" else
            candidate["kind"] == "propose" and (candidate["recipient"] is None or actor == candidate["recipient"])
            if kind in {"accept", "counter", "withdraw"} else
            candidate["recipient"] in {None, actor}
        )
        offer_ref = _string(row.get("offer_ref"))
        if kind == "counter" and (
            offer_ref not in offers or offers[offer_ref]["speaker"] != actor or not offers[offer_ref]["active"]
        ):
            relevant = False
        if not refs or not relevant:
            invalid.append(f"{action}/{kind}: cannot bind the reaction to an eligible actor, action and evidence cue")
            continue
        reaction = {"action": action, "actor": actor, "kind": kind, "gap": gap or None, "refs": refs,
                    "effect": effect if effect in EFFECTS else None, "offer_ref": offer_ref or None}
        if reaction not in reactions:
            reactions.append(reaction)

    for gap, result in gaps.items():
        result["changes_candidates"] = [name for name, action in actions.items() if gap in action["requires"]]
    structured = {
        "draft_message": draft, "planned_action": _string(proposal.get("planned_action")),
        "gaps": gaps, "actions": actions, "reactions": reactions,
        "constraints": {"deadline": state.deadline, "source": state.deadline_ref, "turn": state.turn,
                        "turn_order": state.order, "word_limit": state.word_limit},
        "input_issues": invalid,
    }
    return structured, invalid


def _reply_turn(state: VisibleState, role: str, now: int | None) -> int | None:
    if now is None or role not in state.order:
        return None
    return now if state.order.index(role) > state.order.index(state.seat) else now + 1


def _next_options(
    actions: dict, gaps: dict, turn: int | None, state: VisibleState, offers: dict,
    completed: set[str] | None = None,
) -> dict:
    usable, waiting = [], {}
    if turn is not None and state.deadline is not None and turn > state.deadline:
        return {"feasible": [], "blocked": {}, "closed": True}
    for name, action in actions.items():
        kind = action["kind"]
        needs = [key for key in action["requires"] if gaps.get(key) != "supports"]
        unfinished = [row["action"] for row in action["after"] if row["action"] not in (completed or set())]
        if action["invalid"]:
            waiting[name] = "invalid visible grounding"
        elif needs:
            waiting[name] = "unresolved or blocking " + ",".join(needs)
        elif unfinished:
            waiting[name] = "required work pending " + ",".join(unfinished)
        elif kind == "accept" and not _offer_open(state, offers, action["offer_ref"], turn):
            waiting[name] = "no live offer"
        elif kind in ASK_KINDS and all(gaps[key] != "unknown" for key in action["asks"]):
            waiting[name] = "requested information already received"
        elif kind in ASK_KINDS | {"propose"}:
            role = action["recipient"] or (state.seats[1] if len(state.seats) == 2 else "")
            window = reply_window(state, role, turn)
            budget = window["review_replies"] if kind in ASK_KINDS else window["partner_replies"]
            if budget == 0:
                waiting[name] = "no time to receive and act on a reply"
            elif budget is None:
                waiting[name] = "reply/confirmation window unknown"
            else:
                usable.append(name)
        else:
            usable.append(name)
    return {"feasible": usable, "blocked": waiting, "closed": False}


def _offer_open(state: VisibleState, offers: dict, ref: str | None, turn: int | None) -> bool:
    offer = offers.get(ref)
    return bool(offer and offer["active"] and state.live(offer["ref"], turn))


def _simulate(state: VisibleState, structured: dict, offers: dict, model: Any) -> dict:
    actions, gaps = structured["actions"], structured["gaps"]
    status = {
        key: gap["answer"]["effect"] or "received" if gap["answer"] else "unknown"
        for key, gap in gaps.items()
    }
    rows = []
    for action_id, action in actions.items():
        kind = action["kind"]
        initial = _next_options({action_id: action}, status, state.turn, state, offers)
        alternatives = [r for r in structured["reactions"] if r["action"] == action_id]
        if kind in {"accept", "submit"}:
            alternatives = []
        for reaction in alternatives or [None]:
            branch = dict(status)
            completed = set()
            branch_offers = {ref: dict(offer) for ref, offer in offers.items()}
            turn = state.turn
            actor = reaction["actor"] if reaction else action["recipient"]
            actor = actor or (state.seats[1] if len(state.seats) == 2 else "")
            reply = _reply_turn(state, actor, turn)
            terminal, explanation, updates = None, None, []
            result_terms = None
            reply_range = [turn, turn + 1] if reply is None and turn is not None and actor in state.seats else None
            reply_available = state.deadline is not None and (
                reply is not None and reply <= state.deadline
                or reply_range is not None and reply_range[1] <= state.deadline
            )
            can_act = (
                not action["invalid"] and not initial["closed"] and not action["after"]
                and all(status.get(key) == "supports" for key in action["requires"])
            )
            if kind in ASK_KINDS and all(status[key] != "unknown" for key in action["asks"]):
                can_act = False
            if not can_act:
                explanation = action["invalid"] or initial["blocked"].get(action_id) or "deadline passed"
            elif kind in {"accept", "submit"}:
                if state.deadline is None or turn is None:
                    explanation = "submission window unavailable"
                elif kind == "accept" and not _offer_open(state, offers, action["offer_ref"], turn):
                    explanation = "no live offer to confirm"
                else:
                    terminal = "confirmed" if kind == "accept" else "submitted"
                    result_terms = action["terms"]
                    updates.append({"kind": terminal, "turn": turn, "refs": action["refs"]})
            else:
                if action["assign"]:
                    updates.append({"kind": "assignment_sent", "turn": turn, **action["assign"],
                                    "owner_acceptance": None, "origin": "candidate"})
                if kind == "complete":
                    completed.add(action_id)
                    updates.append({"kind": "work_completed_if_action_is_executed", "turn": turn,
                                    "action": action_id, "refs": action["refs"]})
                if kind in ASK_KINDS:
                    updates.append({"kind": "request_sent", "turn": turn, "to": actor, "gaps": action["asks"]})
                elif kind == "propose":
                    updates.append({"kind": "offer_sent", "turn": turn, "to": actor, "terms": action["terms"]})
                next_turn = None if turn is None else turn + 1
                if reaction is None:
                    explanation = "reaction unknown"
                elif not reply_available:
                    explanation = "reply arrives outside the known window" if reply is not None and state.deadline is not None else "reply timing unknown"
                else:
                    response_kind = reaction["kind"]
                    updates.append({"kind": response_kind, "turn": reply, "turn_range": reply_range, "actor": actor,
                                    "origin": "assumed", "refs": reaction["refs"]})
                    if response_kind == "disclose":
                        branch[reaction["gap"]] = reaction["effect"] or "received"
                        updates.append({"kind": "information_received", "gap": reaction["gap"],
                                        "condition": branch[reaction["gap"]], "belief": None, "turn": reply})
                    elif response_kind == "accept":
                        terminal, result_terms = "confirmed", action["terms"]
                    elif response_kind == "withdraw":
                        terminal = "no_agreement"
                    elif response_kind == "counter":
                        for ref, offer in branch_offers.items():
                            if offer["speaker"] == actor:
                                offer["active"] = ref == reaction["offer_ref"]
                    if reply is not None and next_turn is not None:
                        next_turn = max(next_turn, reply + int(reply == turn))
                turn = next_turn
            options = {"feasible": [], "blocked": {}, "closed": False} if terminal else _next_options(
                actions, branch, turn, state, branch_offers, completed
            )
            window = reply_window(state, actor, turn)
            if terminal:
                window["partner_replies"] = 0
                window["review_replies"] = 0
            confirm = [name for name in options["feasible"] if actions[name]["kind"] in {"submit", "accept"}]
            continue_with = [name for name in options["feasible"] if actions[name]["kind"] in ASK_KINDS | {"propose"}]
            outcome_score = None
            if terminal == "no_agreement" and model:
                outcome_score = model.no_agreement
            elif terminal == "confirmed" and model:
                outcome_score = score_terms(model, result_terms).get(model.objective)
            rows.append({
                "action": action_id, "action_possible": can_act, "assumption": reaction,
                "before": {"turn": state.turn, "information": dict(status), "candidate_refs": action["refs"],
                           "deadline_source": state.deadline_ref},
                "updates": updates, "after": {"turn": turn, "information": branch, "window": window,
                           "can_continue": continue_with, "can_confirm": confirm, "options": options,
                           "completed_actions": sorted(completed)},
                "terminal": terminal, "outcome_score": outcome_score, "reason": explanation,
            })
    return {"branches": rows, "probabilities": None}


def _signature(row: dict) -> tuple:
    after = row["after"]
    return (
        row["terminal"], row["outcome_score"], after["options"]["closed"],
        tuple(after["information"].items()), tuple(after["can_confirm"]), tuple(after["can_continue"]),
        after["window"]["review_replies"],
    )


def _execution(state: VisibleState, structured: dict, sim: dict, limit: int) -> dict:
    actions = structured["actions"]
    groups: dict[str, list] = {}
    for row in sim["branches"]:
        if row["action_possible"]:
            groups.setdefault(row["action"], []).append(row)
    conditioned = {
        name for name, rows in groups.items()
        if len({_signature(row) for row in rows if row["assumption"] and not row["reason"]}) >= 2
    }
    differences = [
        [left, right] for index, left in enumerate(groups)
        for right in list(groups)[index + 1:] if (
            {_signature(row) for row in groups[left]} != {_signature(row) for row in groups[right]}
            and (left in conditioned or right in conditioned)
        )
    ]

    def render(row: dict) -> str:
        action_id, after = row["action"], row["after"]
        assumed = row["assumption"]
        condition = "currently available" if assumed is None else f"{assumed['kind']} if {assumed['actor']} acts [{','.join(assumed['refs'])}]"
        parts = [f"{action_id} / {condition}"]
        if row["terminal"]:
            parts.append(row["terminal"])
        if row["outcome_score"] is not None:
            parts.append(f"points {row['outcome_score']}")
        for key, value in after["information"].items():
            if row["before"]["information"][key] != value:
                parts.append(f"{key} becomes {value}")
        if after["turn"] is not None:
            parts.append(f"R{after['turn']}")
        window = after["window"]
        if window["review_replies"] is not None:
            parts.append(f"review turns {window['review_replies']} / final confirmation R{window['latest_confirmation']}")
        parts.append(f"continue {','.join(after['can_continue']) or 'none'}")
        parts.append(f"confirm {','.join(after['can_confirm']) or 'none'}")
        if row["reason"]:
            parts.append(row["reason"])
        return " · ".join(parts)

    lines = [render(row) for row in sim["branches"]]
    full = "\n".join(lines)
    reason = None
    if not differences:
        reason = "No reliable difference. Need two grounded actions and an action with distinct grounded reply consequences."
    header = "Conditional results. Probabilities unknown."
    selected = (differences[0] if differences else [])
    preferred = [
        render(row) for name in selected for row in groups[name]
        if row["assumption"] and not row["reason"] or len(groups[name]) == 1
    ]
    preferred = list(dict.fromkeys(preferred))
    shown = reason or header
    shown_lines = []
    if not reason:
        for line in [*preferred, *lines]:
            if line not in shown_lines and len("\n".join([shown, *shown_lines, line])) <= limit:
                shown_lines.append(line)
        if any(line not in shown_lines for line in preferred):
            reason = "Decision-changing branch comparison exceeds the display budget."
    shown = (reason or "\n".join([shown, *shown_lines]))[:limit]
    return {
        "full": full, "shown": shown, "valid": reason is None, "truncated": len(shown_lines) != len(set(lines)),
        "reason": reason, "action_pairs": differences, "branching_actions": sorted(conditioned),
        "shown_lines": shown_lines if reason is None else [],
    }


def evaluate(snapshot: dict, proposal: dict, *, execution_limit: int = 900) -> dict:
    """Evaluate a proposal without updating the snapshot or consulting any external state."""
    state = reconstruct(snapshot)
    model = payoff_model(state)
    offers = visible_offers(model, state)
    structured, _ = _normalize(state, proposal, offers, model)
    candidates = [(name, action["terms"]) for name, action in structured["actions"].items() if action["terms"] is not None]
    candidates.extend((f"offer:{ref}", offer["terms"]) for ref, offer in offers.items() if offer["active"])
    sim = _simulate(state, structured, offers, model)
    view = state.view()
    view["offers"] = list(offers.values())
    for entry in view["sources"]:
        entry.pop("text")
    return {
        "state": view, "solver": solve(model, candidates), "sim": sim,
        "sim_without_payoffs": {**sim, "branches": [
            {key: value for key, value in row.items() if key != "outcome_score"} for row in sim["branches"]
        ]},
        "draft": check_draft(state, model, offers, structured), "structured": structured,
        "execution": _execution(state, structured, sim, min(900, max(1, execution_limit))),
    }
