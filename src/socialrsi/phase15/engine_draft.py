"""Read-only checks on the actual draft and its cited planned action."""

from __future__ import annotations

import re

from .engine_numeric import PayoffModel, parse_terms, score_terms
from .engine_state import CONDITIONAL, CONFIRM, VisibleState

CLAIM_POINTS = re.compile(r"\b(?:joint|team|combined|total)(?:\s+\w+){0,3}\s*(?:=|:|is|of|scores?)\s*(\d[\d,]*)\b", re.I)
ACTIVE_ACCEPT = re.compile(r"(?:^|[,;]\s*)(?:(?:then\s+)?(?:I|we)(?:'ll| would| will)?\s+)?(?:agree|accept|take(?: it| your \w+)|deal)\b", re.I)
ACTIVE_REJECT = re.compile(r"\b(?:won't|cannot|can't|do not|don't|did not|didn't|reject(?:ed)?|decline(?:d)?)\b.{0,30}\b(?:take|accept|offer|deal|agree)\b", re.I)
QUOTE = re.compile(r'(?:"[^"\n]+"|“[^”\n]+”|‘[^’\n]+’)')


def check_draft(state: VisibleState, model: PayoffModel | None, offers: dict, proposal: dict) -> dict:
    text = proposal["draft_message"]
    if not text:
        return {"status": "unknown", "messages": [], "missing": "draft_message"}
    action = proposal["actions"].get(proposal["planned_action"], {})
    kind = action.get("kind")
    alerts = []

    def note(code: str, detail: str, excerpt: str, refs: list[str] | None = None) -> None:
        alert = {"code": code, "detail": detail, "excerpt": excerpt, "refs": refs or ["TASK"]}
        if alert not in alerts:
            alerts.append(alert)

    if state.word_limit and len(text.split()) > state.word_limit:
        note("word_limit", f"Public limit is {state.word_limit} words", text[:120])
    stripped = QUOTE.sub("", text)
    clauses = [part.strip() for part in re.split(r"(?<=[.!?])(?:\s+|$)|\n+", stripped) if part.strip()]
    acceptance = []
    for clause in clauses:
        if ACTIVE_REJECT.search(clause) or re.match(r"^(?:you|they)\s+(?:say|said|offered|accept)", clause, re.I):
            continue
        match = ACTIVE_ACCEPT.search(clause)
        conditional = CONDITIONAL.search(clause)
        if kind == "propose" and conditional and match and re.search(r"\b(?:I|we)\b", clause, re.I):
            note("conditional_concession", "Conditional acceptance conflicts with the proposed stance", clause)
        elif match and not conditional:
            acceptance.append(clause)
    current_offer = offers.get(action.get("offer_ref"), {})
    if acceptance and kind in {"propose", "ask", "ask_assign", "wait"}:
        note("acceptance_action_mismatch", "Explicit acceptance differs from the selected action", acceptance[0])
    if kind == "accept":
        if not current_offer.get("active"):
            note("unavailable_offer", "The selected offer cannot be confirmed", text[:160],
                 [action["offer_ref"]] if action.get("offer_ref") else None)
        elif not acceptance:
            note("missing_explicit_acceptance", "Selected acceptance has no unqualified agreement", text[:160])
    if state.deadline and state.turn and state.turn > state.deadline:
        note("expired_submission_window", "The current turn is after the confirmed closing round", text[:120],
             [state.deadline_ref] if state.deadline_ref else None)
    prior = None
    agreement = None
    for source in state.sources.values():
        if not state.live(source.id):
            continue
        if (
            CONFIRM.match(source.text) and not CONDITIONAL.search(source.text) and not ACTIVE_REJECT.search(source.text)
            and prior and source.speaker in state.seats and prior["speaker"] != source.speaker
        ):
            terms = parse_terms(model, state, source.text, source.speaker)
            if terms is None or terms == prior["terms"]:
                agreement = {"terms": prior["terms"], "refs": [prior["ref"], source.id]}
        if source.id in offers:
            prior = offers[source.id]
    if agreement and kind in {"propose", "accept"} and action.get("terms") != agreement["terms"]:
        note("prior_commitment", "The selected terms differ from an explicit earlier agreement", text[:160], agreement["refs"])
    if kind in {"propose", "ask", "ask_assign", "wait"} and re.search(
        r"\b(?:already agreed|(?:deal|agreement) is (?:final|confirmed|locked)|we have a deal)\b", stripped, re.I
    ) and not agreement:
        note("unconfirmed_agreement", "The draft declares a deal without visible matching agreement", text[:160])

    terms = parse_terms(model, state, stripped, state.seat)
    if model and kind in {"propose", "accept"}:
        if terms is not None and action.get("terms") is not None and terms != action["terms"]:
            note("terms_action_mismatch", "The draft terms differ from the selected terms", text[:160])
        elif kind == "propose" and model.options and terms is None:
            note("public_format", "Public format requires one explicit option for every issue", text[:160])
        elif kind == "propose" and model.counts and terms is None and any(
            re.search(rf"\b\d+\s+{re.escape(item)}s?\b", stripped, re.I) for item in model.counts
        ):
            note("unverified_allocation", "Explicit quantities do not resolve to one complete public allocation", text[:160])
    format_line = re.search(r"as a line ['\"]([A-Z][A-Z ]+:)\s*<[^>]+>['\"]", state.task)
    if format_line and kind == "submit" and not re.search(
        rf"(?m)^\s*{re.escape(format_line[1])}\s+\S", text
    ):
        note("public_format", "The decision line does not match the public submission format", text[:160])

    if terms is None and kind == "accept" and acceptance and current_offer.get("active"):
        terms = current_offer["terms"]
    if model and terms is not None:
        points = score_terms(model, terms)
        if points.get("joint") is not None:
            for clause in clauses:
                if CONDITIONAL.search(clause) or ACTIVE_REJECT.search(clause) or re.search(r"\byou (?:said|claimed)\b", clause, re.I):
                    continue
                match = CLAIM_POINTS.search(clause)
                if match and int(match[1].replace(",", "")) != points["joint"]:
                    note("incorrect_point_claim", "The asserted score conflicts with the explicit terms", clause,
                         list(dict.fromkeys(model.refs.values())))
    return {"status": "alerts" if alerts else "clean", "messages": alerts}
