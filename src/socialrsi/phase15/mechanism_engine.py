"""Versioned collaborative mechanism replay on frozen visible evidence."""

from __future__ import annotations

import re

from .engine import _ids, _records, _role_refs, _string
from .engine_draft import check_draft
from .engine_state import VisibleState, reconstruct
from .mechanism_rules import PublicRules, public_rules, publication_error

VERSION = "mechanism_v2"
PROPOSAL_SCHEMA = """Return JSON with one next message and a small executable plan. Use only visible sources.
{"draft_message":"actual next message","planned_action":"ask_now",
 "gaps":[{"id":"g","question":"one specific decision-changing unknown",
 "basis":{"ref":"TASK","quote":"verbatim decision criterion"},
 "holders":[{"role":"exact seat name","refs":["M0001"]}],
 "answer":null}],
 "actions":[{"id":"ask_now","kind":"ask","asks":["g"],"recipient":"exact seat name","refs":["M0001"]},
 {"id":"secondary_first","kind":"secondary","refs":["M0001"]},
 {"id":"decide","kind":"submit","requires":["g"],"refs":["TASK"]}]}
Use an answer only for a real disclosed answer: {"ref":"M0001","quote":"exact text","effect":"supports|blocks"}.
Add a decision path for new usable information and another candidate grounded in the visible prefix.
If a latest-by-cutoff artifact can be issued now, use kind=publish with exact message text and optionally a
later publish action with revise_of set to the first action's ID, or a visible publication message ID.
An update-dependent revision may omit exact text when future content is unknown. A public prerequisite may
be cited as after:[{"action":"candidate id of secondary work","ref":"TASK","quote":"exact public ordering rule"}].
Reactions are optional. A repeat may be cited as {"action":"ask_now","kind":"repeat","gap":"g","ref":"M0001","quote":"exact prior text"}.
Use no more than two gaps and five actions. Omit unsupported or empty fields."""

KINDS = {"ask", "ask_assign", "secondary", "wait", "publish", "submit"}
ASK = {"ask", "ask_assign"}
EFFECTS = {"supports", "blocks"}
ORDERING = re.compile(r"\b(?:must|only|before|after|until|first|required)\b", re.I)
UNRESOLVED = re.compile(
    r"\b(?:unknown|unconfirmed|unverified|unavailable|"
    r"(?:no|without)\s+(?:verified|confirmed|available)\b|"
    r"(?:cannot|can't|couldn't|could not|unable to)\s+(?:verify|confirm|check)|"
    r"(?:lack|still need|do not have|don't have)\s+(?:any\s+)?(?:confirmation|verification|an? answer))\b", re.I,
)
CONDITIONAL = re.compile(r"^\s*(?:if|unless|assuming|suppose|subject to|provided)\b|\b(?:maybe|possibly|might|would if)\b", re.I)


def _citation(state: VisibleState, raw: object) -> dict | None:
    if not isinstance(raw, dict):
        return None
    ref, quote = raw.get("ref"), raw.get("quote")
    if isinstance(ref, str) and isinstance(quote, str) and quote.strip() and state.live(ref) and quote in state.sources[ref].text:
        source = state.sources[ref]
        return {"ref": ref, "quote": quote, "speaker": source.speaker, "status": source.status}
    return None


def _normalize(state: VisibleState, rules: PublicRules, proposal: dict) -> dict:
    gaps, actions, issues = {}, {}, []
    for raw in _records(proposal.get("gaps")):
        gap = _string(raw.get("id"), 32)
        question = _string(raw.get("question"), 240)
        if not _ids([gap]) or gap in gaps or not question:
            issues.append("invalid or duplicate gap")
            continue
        holders = {}
        for holder in _records(raw.get("holders")):
            role = holder.get("role")
            refs = _role_refs(state, role, holder.get("refs")) if isinstance(role, str) and role != state.seat else []
            if refs:
                holders[role] = refs
        basis = _citation(state, raw.get("basis"))
        if basis is None or state.sources[basis["ref"]].kind not in {"task", "event", "environment", "notice", "public_event"}:
            basis = None
            issues.append(f"{gap}: decision criterion has no verifiable public quotation")
        answer = _citation(state, raw.get("answer"))
        if answer:
            effect = raw["answer"].get("effect")
            relevant_speaker = answer["speaker"] in holders or answer["status"] == "observed"
            source_text = state.sources[answer["ref"]].text
            start = source_text.index(answer["quote"])
            preceding = re.split(r"(?<=[.!?])\s+|\n", source_text[:start])[-1]
            clause = preceding + answer["quote"]
            substantive = not (UNRESOLVED.search(clause) or CONDITIONAL.search(clause))
            answer["effect"] = effect if isinstance(effect, str) and effect in EFFECTS and relevant_speaker and substantive else None
        elif raw.get("answer") is not None:
            issues.append(f"{gap}: purported answer is absent from live visible evidence")
        gaps[gap] = {"question": question, "possible_holders": holders, "basis": basis, "answer": answer}
    publication_text = {
        s.id: s.text for s in state.sources.values()
        if s.speaker == state.seat and s.id != "TASK" and state.live(s.id)
        and rules.header and s.text.lstrip().startswith(rules.header)
        and not publication_error(s.text, state.task, rules)
    }
    for raw in _records(proposal.get("actions")):
        name, kind = _string(raw.get("id"), 32), _string(raw.get("kind"), 32)
        kind = "secondary" if kind in {"assign", "complete"} else kind
        if not _ids([name]) or name in actions or kind not in KINDS:
            issues.append("invalid or duplicate action")
            continue
        requires, asks = _ids(raw.get("requires")), _ids(raw.get("asks"))
        recipient, revise_of = _string(raw.get("recipient")), _string(raw.get("revise_of"))
        refs = state.refs(raw.get("refs"))
        message = raw.get("message") if isinstance(raw.get("message"), str) else ""
        if kind == "publish" and not message and name == proposal.get("planned_action"):
            message = str(proposal.get("draft_message") or "")
        after = []
        reason = None
        for rule in _records(raw.get("after")):
            citation = _citation(state, rule)
            predecessor = _string(rule.get("action"), 32)
            if not citation or citation["ref"] != "TASK" or not ORDERING.search(citation["quote"]) or predecessor == name:
                reason = "prerequisite has no relevant public rule citation"
            else:
                after.append(predecessor)
        if not refs:
            reason = "missing live source citations"
        elif any(gap not in gaps for gap in (*requires, *asks)):
            reason = "unknown information condition"
        elif kind in ASK and (not asks or any(recipient not in gaps[gap]["possible_holders"] for gap in asks)):
            reason = "recipient lacks a visible connection to the requested condition"
        elif kind in {"publish", "submit"} and not rules.authorized_to_publish:
            reason = "public task designates a different publishing seat"
        elif revise_of and kind != "publish":
            reason = "only a publication candidate can revise a prior artifact"
        elif kind == "publish" or kind == "submit" and message:
            if revise_of and not rules.replacement_rule:
                reason = "no public rule permits replacing the prior publication"
            elif not revise_of or message:
                reason = publication_error(message, state.task, rules)
            elif not requires:
                reason = "revision without exact text requires an identified future update"
        if message and state.word_limit and len(message.split()) > state.word_limit:
            reason = "publication exceeds the public word limit"
        actions[name] = {
            "kind": kind, "asks": asks, "requires": requires, "recipient": recipient, "refs": refs,
            "message": message, "revise_of": revise_of, "after": after, "invalid": reason,
        }
    for name, action in actions.items():
        if any(actions.get(work, {}).get("kind") != "secondary" for work in action["after"]):
            action["invalid"] = "prerequisite does not name secondary work"
        prior = action["revise_of"]
        if prior and (
            prior == name or prior not in publication_text and (
                actions.get(prior, {}).get("kind") != "publish" or actions[prior]["revise_of"]
            )
        ):
            action["invalid"] = "revision has no grounded prior publication"
        if action["invalid"]:
            issues.append(f"{name}: {action['invalid']}")
    reactions = []
    for raw in _records(proposal.get("reactions")):
        if raw.get("kind") != "repeat":
            continue
        action, gap = _string(raw.get("action")), _string(raw.get("gap"))
        candidate = actions.get(action, {})
        citation = _citation(state, raw)
        if candidate.get("kind") in ASK and gap in candidate["asks"] and citation:
            reactions.append({"action": action, "kind": "repeat", "gap": gap, **citation})
    return {
        "draft_message": str(proposal.get("draft_message") or ""), "planned_action": _string(proposal.get("planned_action")),
        "gaps": gaps, "actions": actions, "reactions": reactions, "initial_publications": publication_text,
        "constraints": {
            "turn": rules.turn, "deadline": rules.deadline, "deadline_source": state.deadline_ref,
            "posted_this_round": sorted(rules.posted) if rules.one_message else None, "turn_order": rules.order,
            "replaceable_until_cutoff": bool(rules.replacement_rule), "replacement_rule": rules.replacement_rule,
            "publication_header": rules.header, "elapsed_time_limit": rules.wall_clock,
            "rounds_convert_to_elapsed_time": None, "word_limit": state.word_limit,
        }, "input_issues": issues,
    }


def _blocked(action: dict, info: dict, completed: set, publications: dict) -> str | None:
    if action["invalid"]:
        return action["invalid"]
    if any(name not in completed for name in action["after"]):
        return "public prerequisite pending"
    if any(info.get(gap) != "supports" for gap in action["requires"]):
        return "decision evidence pending or blocks action"
    if action["revise_of"] and action["revise_of"] not in publications:
        return "base publication pending"
    if action["kind"] in ASK and not any(info.get(gap) is None for gap in action["asks"]):
        return "requested evidence is already disclosed"
    return None


def _decision_state(actions: dict, info: dict, completed: set, publications: dict) -> list[str]:
    return [
        name for name, action in actions.items()
        if action["kind"] in {"publish", "submit"}
        and name not in publications and not _blocked(action, info, completed, publications)
    ]


def _timing(rules: PublicRules, actor: str, now: int) -> dict:
    options = rules.reply_options(actor, now)
    cutoff = rules.deadline
    return {
        "request": now, "possible_receipt_rounds": sorted({receipt for receipt, _ in options}),
        "possible_use_rounds": sorted({use for _, use in options}),
        "usable_by_cutoff": sorted({use for _, use in options if use <= cutoff}),
        "some_orders_miss_cutoff": any(use > cutoff for _, use in options),
    }


def _mechanism(structured: dict, rules: PublicRules) -> dict:
    actions, gaps = structured["actions"], structured["gaps"]
    initial = {gap: (row["answer"] or {}).get("effect") for gap, row in gaps.items()}
    pubs = structured["initial_publications"]
    result = {"version": VERSION, "branches": [], "comparisons": [], "initial_information": initial, "reason": None}
    now, cutoff = rules.turn, rules.deadline
    if now is None or cutoff is None or now > cutoff:
        result["reason"] = "No open, round-based decision window is grounded in the visible rules."
        return result
    available = {
        name: action for name, action in actions.items()
        if not _blocked(action, initial, set(), pubs)
    }
    for name, action in available.items():
        kind = action["kind"]
        if kind not in ASK:
            published = dict(pubs)
            if kind == "publish" and action["message"]:
                published[name] = action["message"]
            revisable = kind == "publish" and bool(rules.replacement_rule) and now < cutoff
            remaining = _decision_state(actions, initial, {name}, published) if now < cutoff and (revisable or kind not in {"submit", "publish"}) else []
            result["branches"].append({
                "action": name, "condition": "action taken", "publications": list(published),
                "state": "published_replaceable" if revisable else "closed" if kind in {"submit", "publish"} else "open",
                "decision_options": remaining, "deadline": cutoff,
                "next_own_round": now + 1 if revisable or now < cutoff and kind not in {"submit", "publish"} else None,
            })
            continue
        for gap in action["asks"]:
            if not gaps[gap]["basis"] or initial[gap] is not None:
                continue
            timing = _timing(rules, action["recipient"], now)
            if not timing["usable_by_cutoff"]:
                continue
            repeat = next((row for row in structured["reactions"] if row["action"] == name and row["gap"] == gap), None)
            baseline = _decision_state(actions, initial, set(), pubs)
            outcomes = {}
            for condition, effect in (("new evidence supports", "supports"), ("new evidence blocks", "blocks"),
                                      ("no new evidence", None)):
                outcome = _decision_state(actions, {**initial, gap: effect}, set(), pubs)
                outcomes[condition] = outcome
                result["branches"].append({
                    "action": name, "gap": gap, "condition": condition, "supported_followup": outcome,
                    "evidence_state": effect, "assumes_disclosure": effect is not None, "belief": None,
                    "timing": timing, "deadline": cutoff, "repeat_example": repeat if effect is None else None,
                })
            changed = outcomes["new evidence supports"] != baseline
            for alternative, other in available.items():
                if other["kind"] not in {"secondary", "wait", "publish"}:
                    continue
                completed = {alternative} if other["kind"] == "secondary" else set()
                delayed = _timing(rules, action["recipient"], now + 1) if (
                    now < cutoff and not _blocked(action, initial, completed, pubs)
                ) else None
                if other["kind"] == "publish" and not rules.replacement_rule:
                    delayed = None
                opened_after_publication = []
                if other["kind"] == "publish" and delayed and delayed["usable_by_cutoff"]:
                    with_publication = _decision_state(
                        actions, {**initial, gap: "supports"}, set(), {**pubs, alternative: other["message"]},
                    )
                    opened_after_publication = [
                        candidate for candidate in with_publication if actions[candidate]["revise_of"] == alternative
                    ]
                if not changed and not opened_after_publication:
                    continue
                result["comparisons"].append({
                    "ask": name, "alternative": alternative, "alternative_kind": other["kind"], "gap": gap,
                    "recipient": action["recipient"], "criterion": gaps[gap]["basis"], "ask_now": timing,
                    "holder_refs": gaps[gap]["possible_holders"][action["recipient"]],
                    "subject_to_reply": outcomes["new evidence supports"],
                    "if_missing_repeated_or_blocks": baseline,
                    "ask_after_alternative": delayed, "if_published_then_updated": opened_after_publication,
                    "deadline": cutoff,
                })
    return result


def _range(rounds: list[int]) -> str:
    return "/".join(f"R{round_no}" for round_no in rounds) if rounds else "after cutoff"


def _render(mechanism: dict, limit: int) -> dict:
    lines = []
    for item in mechanism["comparisons"]:
        first = item["ask_now"]
        second = item["ask_after_alternative"]
        without = ", ".join(item["if_missing_repeated_or_blocks"]) or "none"
        with_update = ", ".join(item["subject_to_reply"]) or "none"
        alternative = f"{item['alternative']} first, then ask: " + (
            f"receipt {_range(second['possible_receipt_rounds'])}, usable {_range(second['usable_by_cutoff'])}"
            if second else "no later request in this decision window"
        )
        if item["if_published_then_updated"]:
            alternative += f". Valid base stays active, with revision available on a supporting update ({', '.join(item['if_published_then_updated'])})"
        source_ids = ",".join(dict.fromkeys([*item["holder_refs"], item["criterion"]["ref"]]))
        lines.append(
            f"{item['ask']} now to {item['recipient']} [{source_ids}] yields receipt {_range(first['possible_receipt_rounds'])}, "
            f"usable {_range(first['usable_by_cutoff'])}. Fresh supporting evidence enables {with_update}. "
            f"missing, repeated or blocking update leaves {without}. {alternative}. Cutoff R{item['deadline']}."
        )
    header = "Conditional outcomes. Reply order may vary. Round-based only."
    selected = []
    for line in lines:
        if len("\n".join([header, *selected, line])) <= limit:
            selected.append(line)
    reason = None if selected else mechanism["reason"] or (
        "No grounded comparison changes a downstream decision or publication before cutoff."
        if not lines else "The grounded comparison exceeds the display limit."
    )
    return {
        "full": "\n".join(lines), "shown": ("\n".join([header, *selected]) if selected else reason)[:limit],
        "valid": bool(selected), "truncated": len(selected) < len(lines), "reason": reason,
        "shown_lines": selected, "action_pairs": [[row["ask"], row["alternative"]] for row in mechanism["comparisons"]],
    }


def evaluate(snapshot: dict, proposal: dict, *, execution_limit: int = 900) -> dict:
    state = reconstruct(snapshot)
    rules = public_rules(state)
    structured = _normalize(state, rules, proposal)
    mechanism = _mechanism(structured, rules)
    state_view = state.view()
    for row in state_view["sources"]:
        row.pop("text")
    sim = {"branches": mechanism["branches"], "probabilities": None}
    return {
        "state": state_view, "structured": structured, "mechanism": mechanism,
        "sim": sim, "sim_without_payoffs": sim, "solver": {"status": "not_applicable"},
        "draft": check_draft(state, None, {}, structured),
        "execution": _render(mechanism, min(900, max(1, execution_limit))),
    }
