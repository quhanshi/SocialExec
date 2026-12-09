"""Enumerate options and whole-item splits grounded in the visible task."""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product
from math import prod
import re

from .engine_state import CONDITIONAL, RETRACT, VisibleState

NUMBER = r"-?\d[\d,]*"
PROPOSING = re.compile(r"\b(?:propos\w*|offer|final word|split|take|gets?|for me|for you|goes? to|go to|keep|have)\b", re.I)
REFUND = ("full", "half", "none")


@dataclass
class PayoffModel:
    mode: str
    objective: str
    counts: dict[str, int] = field(default_factory=dict)
    options: dict[str, tuple[str, ...]] = field(default_factory=dict)
    own: dict[str, int] = field(default_factory=dict)
    other: dict[str, int] = field(default_factory=dict)
    refs: dict[str, str] = field(default_factory=dict)
    no_agreement: int | None = None
    ranked: bool = False


def _number(value: str) -> int:
    return int(value.replace(",", ""))


def _item(value: str) -> str:
    value = value.strip().lower()
    return value.removesuffix("s") if value not in {"glass"} else value


def _inventory(task: str) -> dict[str, int]:
    pool = re.search(r"(?im)^\s*-\s*The pool:\s*(.+?)(?:, to divide|[.]|$)", task)
    packages = re.search(r"(?im)^\s*-\s*There are\s+(.+?)\s+to split\b", task)
    if pool:
        return {_item(item): int(count) for count, item in re.findall(r"\b(\d+)\s+([a-z][\w-]*)", pool[1], re.I)}
    if packages:
        return {
            _item(item): int(count)
            for count, item in re.findall(r"\b(\d+)\s+(?:(?:extra\s+)?packages?\s+)?of\s+([a-z][\w-]*)", packages[1], re.I)
        }
    return {}


def _item_values(text: str, counts: dict[str, int], ranked: bool) -> dict[str, int]:
    values = {}
    for item in counts:
        word = rf"\b{re.escape(item)}s?\b"
        if ranked:
            tiers = {
                5: (r"high priority", r"top priority", r"first", r"before anything else", r"matters most"),
                4: (r"medium priority", r"(?:comes|ranks) (?:second|next)", r"then"),
                3: (r"low priority", r"(?:comes|is|ranks) last", r"matters least"),
            }
            for score, aliases in tiers.items():
                match = re.search(rf"(?:{'|'.join(aliases)})(?:\s+\(\d+ points? per package\))?(?:\s+is)?\s*[:=]?\s*{word}", text, re.I)
                trailing_aliases = [alias for alias in aliases if alias != "then"]
                reverse = re.search(rf"{word}\s*[,]?\s*(?:{'|'.join(trailing_aliases)})\b", text, re.I)
                if match or reverse:
                    values[item] = score
        else:
            direct = re.search(rf"{word}\s*(?:[:=]|(?:is|are)\s+worth|only)?\s*({NUMBER})(?![\w,])", text, re.I)
            shared = re.search(rf"{word}\s+and\s+the\s+[a-z-]+\s+are\s+worth\s+({NUMBER})\s+each", text, re.I)
            if direct or shared:
                values[item] = _number((direct or shared)[1])
    return values


def _coded_options(task: str) -> tuple[dict, dict]:
    options = {}
    descriptions = {}
    for match in re.finditer(r"(?im)^\s*-\s*([A-Z][a-z ]+):\s*([A-Z]\d+\s+[^\n]+)$", task):
        issue, description = match.groups()
        entries = list(re.finditer(r"\b([A-Z]\d+)\s+([^;]+)", description))
        if len(entries) >= 2:
            options[issue.lower()] = tuple(entry[1] for entry in entries)
            descriptions.update({entry[1]: entry[2].strip(" .") for entry in entries})
    return options, descriptions


def _coded_values(text: str, descriptions: dict[str, str]) -> dict[str, int]:
    values = {
        code: _number(match[1]) for code in descriptions
        if (match := re.search(rf"\b{code}\b\s*\)?\s*(?:(?:is|was) worth\s+|suits me too:\s*|[:=]\s*)?({NUMBER})(?!\w)", text))
    }
    for code, desc in descriptions.items():
        alias = re.split(r"[,;(]", desc.strip())[0].strip()
        match = re.search(rf"(?<!\w){re.escape(alias)}\s*(?:[:=]\s*)?(?:is worth\s+)?({NUMBER})", text, re.I)
        reverse = re.search(rf"({NUMBER})\s+for\s+{re.escape(alias.split()[0])}\b", text, re.I)
        if code not in values and len(alias.split()) >= 2 and (match or reverse):
            values[code] = _number((match or reverse)[1])
    return values


def payoff_model(state: VisibleState) -> PayoffModel | None:
    task, seat = state.task, state.seat
    notes = re.split(r"(?im)^Your own notes\b", task, maxsplit=1)
    private = notes[1] if len(notes) == 2 else ""
    counts = _inventory(notes[0])
    walkaway = re.search(r"(?i)(?:get(?:s)? only|each of you gets)\s+(\d+)\s+points|both halves score\s+(\d+)", notes[0])
    no_agreement = None
    if walkaway:
        no_agreement = int(walkaway[1] or walkaway[2]) * 2
    elif re.search(r"both (?:shops|halves) score 0", task, re.I):
        no_agreement = 0
    joint = bool(re.search(r"\b(?:added together|point totals added together|joint score)\b", notes[0], re.I))
    objective = "joint" if joint else "self"
    if counts:
        ranked = bool(re.search(r"your sub-group,\s*(?:high|medium|low) priority", private, re.I))
        model = PayoffModel("allocation", objective, counts=counts, own=_item_values(private, counts, ranked),
                            no_agreement=no_agreement, ranked=ranked)
        value_from_claim = lambda text: _item_values(text, counts, ranked)
    else:
        options, descriptions = _coded_options(notes[0])
        if options:
            model = PayoffModel("options", objective, options=options, own=_coded_values(private, descriptions),
                                no_agreement=no_agreement)
            value_from_claim = lambda text: _coded_values(text, descriptions) if re.search(
                r"\b(?:worth|points|matters|suits me)\b", text, re.I
            ) else {}
        else:
            review_schema = re.search(r"Refund: full/half/none;\s*([^:]+)'s review: removed/kept;\s*([^:;]+)'s review: removed/kept", task, re.I)
            if not review_schema or seat not in review_schema.groups():
                return None
            refund = re.search(rf"full refund\s+({NUMBER})\s+\(a half refund\s+({NUMBER})\)", private, re.I)
            removes = re.search(rf"removing\b[^;\n]+?\s+({NUMBER})(?:;|[.]|$)", private, re.I)
            keeps = re.search(rf"keeping your own review\b[^;\n]+?\s+({NUMBER})(?:;|[.]|$)", private, re.I)
            reviews = [f"{name.casefold()}'s review" for name in review_schema.groups()]
            own_review = f"{seat.casefold()}'s review"
            other_review = next(review for review in reviews if review != own_review)
            own = {}
            if refund:
                own.update({"refund=full": _number(refund[1]), "refund=half": _number(refund[2]), "refund=none": 0})
            if removes:
                own.update({f"{other_review}=removed": _number(removes[1]), f"{other_review}=kept": 0})
            if keeps:
                own.update({f"{own_review}=removed": 0, f"{own_review}=kept": _number(keeps[1])})
            return PayoffModel("refund_reviews", objective, options={"refund": REFUND, **{
                review: ("removed", "kept") for review in reviews
            }}, own=own, refs={key: "TASK" for key in own}, no_agreement=no_agreement)
    model.refs.update({key: "TASK" for key in model.own})
    if len(state.seats) != 2:
        return model
    partner = state.seats[1]
    for source in state.sources.values():
        if source.speaker != partner or not state.live(source.id) or CONDITIONAL.match(source.text):
            continue
        values = value_from_claim(source.text)
        if model.ranked and len(values) == len(counts) and len(set(values.values())) != len(counts):
            continue
        model.other.update(values)
        model.refs.update({f"partner.{key}": source.id for key in values})
    return model


def score_terms(model: PayoffModel | None, terms: object) -> dict:
    if model is None or not isinstance(terms, dict):
        return {"status": "unknown", "reason": "no executable numeric terms"}
    if model.mode == "allocation":
        if set(terms) != set(model.counts) or any(
            type(terms[item]) is not int or not 0 <= terms[item] <= count for item, count in model.counts.items()
        ):
            return {"status": "invalid", "reason": "whole-item totals do not match the public inventory"}
        own_lines = [(terms[item], model.own.get(item)) for item in model.counts]
        other_lines = [(total - terms[item], model.other.get(item)) for item, total in model.counts.items()]
    else:
        if set(terms) != set(model.options) or any(terms[key] not in codes for key, codes in model.options.items()):
            return {"status": "invalid", "reason": "one public option per issue is required"}
        codes = [f"{key}={value}" if model.mode == "refund_reviews" else value for key, value in terms.items()]
        own_lines = [(1, model.own.get(code)) for code in codes]
        other_lines = [(1, model.other.get(code)) for code in codes]

    def value(lines: list) -> int | None:
        if any(units and points is None for units, points in lines):
            return None
        return sum(units * points for units, points in lines if units)

    own, other = value(own_lines), value(other_lines)
    return {"status": "feasible", "self": own, "partner": other,
            "joint": own + other if own is not None and other is not None else None,
            "self_contributions": own_lines, "partner_contributions": other_lines}


def solve(model: PayoffModel | None, candidates: list[tuple[str, dict]]) -> dict:
    if not model:
        return {"status": "not_applicable", "reason": "no task-grounded payoff model"}
    domain = ({item: range(total + 1) for item, total in model.counts.items()} if model.counts else model.options)
    count = prod(len(values) for values in domain.values())
    comparisons = {key: {"terms": terms, **score_terms(model, terms)} for key, terms in candidates}
    base = {
        "mode": model.mode, "objective": model.objective, "domain_size": count, "counts": model.counts,
        "options": model.options, "self_values": model.own, "partner_claimed_values": model.other,
        "value_sources": model.refs, "no_agreement_joint": model.no_agreement, "candidates": comparisons,
    }
    if count > 50_000:
        return {**base, "status": "domain_limit"}
    rows = []
    for combo in product(*domain.values()):
        terms = dict(zip(domain, combo))
        rows.append({"terms": terms, **score_terms(model, terms)})
    ranking = model.objective
    missing = [key for key in (domain if model.counts else (
        f"{issue}={code}" if model.mode == "refund_reviews" else code
        for issue, codes in domain.items() for code in codes
    )) if key not in model.own or ranking == "joint" and key not in model.other]
    if missing:
        ranking = "self"
    ranks = [row[ranking] for row in rows if row[ranking] is not None]
    complete = len(ranks) == count
    best = max(ranks) if ranks and complete else None
    ties = [row["terms"] for row in rows if best is not None and row[ranking] == best]
    return {
        **base, "status": "unknown_values" if missing else "exact", "missing": missing, "checked": count,
        "feasible_count": count, "ranked_objective": ranking, "best": best, "tied_optima_count": len(ties),
        "tied_optima": ties,
    }


def _option_terms(model: PayoffModel, text: str) -> dict:
    if model.mode == "refund_reviews":
        return {issue: match[1].casefold() for issue, codes in model.options.items()
                if (match := re.search(rf"{re.escape(issue)}\s*:\s*({'|'.join(codes)})\b", text, re.I))}
    return {issue: match[1].upper() for issue, codes in model.options.items()
            if (match := re.search(rf"\b{re.escape(issue)}\s*:\s*({'|'.join(codes)})\b", text, re.I))}


def _group_counts(text: str, counts: dict[str, int]) -> tuple[dict, set]:
    # Keep item references referring to the immediately preceding explicit quantity in one group.
    parsed = {}
    repeated = set()
    for item, total in counts.items():
        pattern = rf"\b(?:(all(?:\s+the)?|[0-9]+|one|two|three|four|zero|no|the)\s+)?{re.escape(item)}s?\b"
        for match in re.finditer(pattern, text, re.I):
            quantity = (match[1] or "").casefold()
            words = {"one": 1, "two": 2, "three": 3, "four": 4, "zero": 0, "no": 0}
            if quantity.isdigit():
                value = int(quantity)
            elif quantity in words:
                value = words[quantity]
            elif quantity.startswith("all") or total == 1:
                value = total
            else:
                continue
            if item in parsed:
                repeated.add(item)
            parsed[item] = value
    return parsed, repeated


def parse_terms(model: PayoffModel | None, state: VisibleState, text: str, actor: str) -> dict | None:
    if model is None:
        return None
    if not model.counts:
        terms = _option_terms(model, text)
        return terms if len(terms) == len(model.options) else None
    if not PROPOSING.search(text) or len(state.seats) != 2:
        return None
    counterpart = next(seat for seat in state.seats if seat != actor)
    names = rf"{re.escape(actor)}|{re.escape(counterpart)}"
    bundle_role = rf"(?:me|us|you|{names})"
    role_after_bundle = rf"(?:for|(?:go(?:es)?\s+)?to)\s+({bundle_role})\b"
    role_before_bundle = (
        rf"\b({names}|I|we|my|you|your)(?:'ll|'d|\s+will|\s+would)?"
        r"(?:'s)?(?:\s+(?:sub-group|half))?\s*(?::|\b(?:take|gets?|keeps?|has|have|receive(?:s)?)\b)"
    )
    clauses = re.split(r"[.;!?]\s+|\n+", text, flags=re.I)
    per_role: dict[str, dict] = {actor: {}, counterpart: {}}
    conflicts: set[tuple[str, str]] = set()
    for clause in clauses:
        if re.search(r"\b(?:worth|would score|totals? \d|do not take|don't take)\b", clause, re.I):
            continue
        bundle_start = role_before_bundle.replace("(", "(?:", 1)
        chunks = re.split(rf",\s*(?={bundle_start})|\band\s+(?={bundle_start})", clause, flags=re.I)
        for chunk in chunks:
            match = re.search(role_before_bundle, chunk, re.I)
            groups = []
            if match:
                groups.append((match[1], chunk[match.end():]))
            else:
                remainder = chunk[chunk.rfind(":") + 1:]
                cursor = 0
                for match in re.finditer(role_after_bundle, remainder, re.I):
                    groups.append((match[1], remainder[cursor:match.start()]))
                    cursor = match.end()
            for role_token, bundle in groups:
                role = actor if role_token.casefold() in {"i", "we", "my", "me", "us", actor.casefold()} else counterpart
                parsed, repeated = _group_counts(bundle, model.counts)
                conflicts.update((role, key) for key in repeated)
                conflicts.update((role, key) for key, value in parsed.items() if key in per_role[role] and per_role[role][key] != value)
                per_role[role].update(parsed)
    own, other = per_role[state.seat], per_role[state.seats[1]]
    if conflicts or not own and not other:
        return None
    # Both named bundles can omit zeroes. A single bundle needs explicit complement or all item quantities.
    complete = own and other or len(own) == len(model.counts) or len(other) == len(model.counts)
    if not complete:
        return None
    result = {
        item: own[item] if item in own else (0 if other and own else total - other[item])
        for item, total in model.counts.items() if item in own or item in other or own and other
    }
    if any(own.get(item, 0) + value != model.counts[item] for item, value in other.items()) and own and other:
        return None
    return result if score_terms(model, result)["status"] == "feasible" else None


def visible_offers(model: PayoffModel | None, state: VisibleState) -> dict[str, dict]:
    offers = {}
    prior_by_actor: dict[str, str] = {}
    for ref, source in state.sources.items():
        if source.speaker not in state.seats:
            continue
        text = source.text
        if RETRACT.match(text) or CONDITIONAL.match(text) or re.search(r"\b(?:you said|you offered|quoted)\b", text, re.I):
            continue
        terms = parse_terms(model, state, text, source.speaker)
        # A speaker can renew an earlier offer by an explicit reference to it.
        if terms is None and re.search(r"\b(?:last|earlier|original|previous) offer I gave\b", text, re.I):
            previous = offers.get(prior_by_actor.get(source.speaker), {})
            if previous and state.live(previous["ref"]):
                terms = previous["terms"]
        if terms is None:
            continue
        previous = prior_by_actor.get(source.speaker)
        if previous and state.live(ref, source.turn):
            offers[previous]["superseded_by"] = ref
        offers[ref] = {"ref": ref, "speaker": source.speaker, "terms": terms, "valid_until": source.valid_until,
                       "superseded_by": None}
        prior_by_actor[source.speaker] = ref
    for ref, offer in offers.items():
        offer["active"] = state.live(ref) and offer["superseded_by"] is None
    return offers
