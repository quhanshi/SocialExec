"""Bind each decision prerequisite to an option from the visible task."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from itertools import combinations
import re
import unicodedata

from .engine import _records
from .engine_draft import check_draft
from .engine_state import reconstruct
from .mechanism_engine import PROPOSAL_SCHEMA as V2_SCHEMA, _mechanism, _normalize, _render
from .mechanism_rules import public_rules

VERSION = "mechanism_v3_scoped"
PROPOSAL_SCHEMA = V2_SCHEMA + """
For tasks with named public options, set each submit or publish candidate's "option" to its exact public
label. A decision in the required format can supply the option. Each option-specific gap must name
that option in its question. Supply its exact "option" when quoting a public criterion shared by all
options. An option-specific quotation must identify the same option.
For a known answer, quote the substantive statement naming the option and reporting the result.
Use a separate prerequisite for each condition the decision needs. Option IDs and gap IDs are labels."""

OPTION_HEADING = r"(?:Options|Choices|Alternatives|Available options)"
OPTIONS = re.compile(
    rf"(?im)^{OPTION_HEADING}:[ \t]*\r?\n"
    r"((?:[ \t]*(?:[-*]|\d+[.)])[ \t]+[^\r\n]+(?:\r?\n|$))+)"
)
CJK = re.compile(r"[\u3400-\u9fff]")
NON_CRITERION_WORDS = frozenset("about after again before could does every have more only round same that their them then these they this those were when where which will with would".split())
NEGATIVE_RESULT = re.compile(
    r"\b(?:can(?:not|'t|’t)|does not|doesn't|did not|didn't|fails? to|failed to|"
    r"unable to|not reachable|not ready|not stable|not viable|blocked|outage persists)\b", re.I
)


def _key(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


@dataclass(frozen=True)
class OptionCatalog:
    labels: dict[str, str]
    aliases: dict[str, str]

    @classmethod
    def from_task(cls, task: str) -> OptionCatalog:
        matches = OPTIONS.search(task)
        names = [re.sub(r"^(?:[-*]|\d+[.)])\s+", "", line.strip())
                 for line in matches[1].splitlines()] if matches else []
        labels = {_key(name): name for name in names}
        candidates = {
            key: set(re.findall(r"[^\W_]+", key))
            for key in labels
        }
        counts = Counter(token for tokens in candidates.values() for token in tokens)
        aliases = {
            token: key for key, tokens in candidates.items() for token in tokens
            if counts[token] == 1 and len(token) > 1 and token not in labels
        }
        return cls(labels, aliases)

    def mentioned(self, text: str) -> set[str]:
        text = _key(text)
        matches = set()
        for label in sorted(self.labels, key=len, reverse=True):
            escaped = re.escape(label)
            pattern = escaped if CJK.search(label) else rf"(?<!\w){escaped}(?!\w)"
            text, count = re.subn(pattern, " ", text)
            if count:
                matches.add(label)
        matches.update(self.aliases[token] for token in re.findall(r"[^\W_]+", text) if token in self.aliases)
        return matches

    def explicit(self, name: object) -> str | None:
        if not isinstance(name, str):
            return None
        key = _key(name)
        return key if key in self.labels else None


def _only(options: set[str]) -> str | None:
    return next(iter(options)) if len(options) == 1 else None


def _criterion_terms(text: str) -> set[str]:
    return set(re.findall(r"[^\W\d_]{4,}", _key(text))) - NON_CRITERION_WORDS


def _with_scope(gap: dict, raw: dict, catalog: OptionCatalog) -> str | None:
    basis = (gap["basis"] or {}).get("quote", "")
    question_scope = catalog.mentioned(gap["question"])
    basis_scope = catalog.mentioned(basis)
    scope = _only(question_scope)
    if not scope or "option" in raw and catalog.explicit(raw["option"]) != scope:
        return None
    if basis_scope == {scope}:
        return scope
    if not basis_scope and "option" in raw and len(_criterion_terms(basis) & _criterion_terms(gap["question"])) >= 2:
        return scope
    return None


def _decision_scope(raw: dict, action: dict, catalog: OptionCatalog, header: str | None) -> str | None:
    declared = catalog.explicit(raw.get("option"))
    first = action["message"].strip().split("\n", 1)[0]
    if header and first.startswith(header):
        formatted = catalog.explicit(first.removeprefix(header).strip())
        return None if "option" in raw and formatted != declared else formatted
    if "option" in raw and declared is None:
        return None
    return declared


def _answer_status(gap: dict, scope: str | None, options: OptionCatalog) -> str:
    answer = gap["answer"]
    if answer is None:
        return "missing"
    mentioned = options.mentioned(answer["quote"])
    if not scope or len(mentioned) != 1:
        return "unknown"
    if mentioned != {scope}:
        return "mismatch"
    if not answer["effect"]:
        return "unknown"
    value = _key(answer["quote"]).strip(" .!?:;,")
    if value == scope or options.aliases.get(value) == scope or answer["quote"].rstrip().endswith(("?", "？")):
        return "unknown"
    option_terms = _criterion_terms(scope)
    question_terms = _criterion_terms(gap["question"]) - option_terms
    reported_terms = _criterion_terms(answer["quote"]) - option_terms
    if len(question_terms & reported_terms) < min(2, len(question_terms)) or not question_terms:
        return "unlinked_condition"
    if answer["effect"] == "supports" and NEGATIVE_RESULT.search(answer["quote"]):
        return "contradictory"
    return answer["effect"]


def _scope_requirements(structured: dict, proposal: dict, task: str) -> dict:
    catalog = OptionCatalog.from_task(task)
    option_field_used = any("option" in row for row in _records(proposal.get("actions")))
    if not catalog.labels and not option_field_used and not re.search(rf"(?im)^{OPTION_HEADING}:", task):
        return {}
    raw_gaps = {row.get("id"): row for row in _records(proposal.get("gaps")) if isinstance(row.get("id"), str)}
    raw_actions = {row.get("id"): row for row in _records(proposal.get("actions")) if isinstance(row.get("id"), str)}
    gaps = structured["gaps"]
    scope_by_gap = {key: _with_scope(gap, raw_gaps.get(key, {}), catalog) for key, gap in gaps.items()}
    answer_status = {
        key: _answer_status(gap, scope_by_gap[key], catalog) for key, gap in gaps.items()
    }
    known = {key: _key(gap["answer"]["quote"]).strip(" .!?;,") for key, gap in gaps.items()
             if answer_status[key] in {"supports", "blocks"}}
    redundant = set()
    for left, right in combinations(known, 2):
        if scope_by_gap[left] != scope_by_gap[right]:
            continue
        smaller, longer = sorted((known[left], known[right]), key=len)
        if smaller and smaller in longer:
            redundant.update((left, right))
    for key, gap in gaps.items():
        answer = gap["answer"]
        if key in redundant:
            answer_status[key] = "duplicate"
        if answer is not None and answer_status[key] not in {"supports", "blocks"}:
            answer["effect"] = None
        gap["evidence_scope"] = {
            "option": catalog.labels.get(scope_by_gap[key]),
            "answer_status": answer_status[key],
        }

    bindings = {}
    for key, action in structured["actions"].items():
        if action["kind"] not in {"submit", "publish"}:
            continue
        option = _decision_scope(raw_actions.get(key, {}), action, catalog, structured["constraints"]["publication_header"])
        action["option"] = catalog.labels.get(option)
        requirements = {}
        for requirement in action["requires"]:
            scope = scope_by_gap.get(requirement)
            status = "unknown" if not option or not scope else "matched" if scope == option else "mismatch"
            reason = {
                "unknown": "public option scope is missing, conflicting, or has multiple matches",
                "matched": "evidence question and public citation name the decision's option",
                "mismatch": "evidence condition concerns a different public option",
            }[status]
            requirements[requirement] = {
                "status": status, "option": catalog.labels.get(scope), "reason": reason,
                "answer_status": answer_status.get(requirement, "missing"),
            }
        statuses = {row["status"] for row in requirements.values()}
        status = "mismatch" if "mismatch" in statuses else "unknown" if not option or "unknown" in statuses else "matched"
        bindings[key] = {"option": catalog.labels.get(option), "status": status, "requirements": requirements}
        if status != "matched":
            reason = f"decision evidence scope {status}"
            action["invalid"] = action["invalid"] or reason
            structured["input_issues"].append(f"{key}: {reason}")
    return bindings


def evaluate(snapshot: dict, proposal: dict, *, execution_limit: int = 900) -> dict:
    """Apply the binding check before the preserved v2 transitions and renderer."""
    state = reconstruct(snapshot)
    rules = public_rules(state)
    structured = _normalize(state, rules, proposal)
    bindings = _scope_requirements(structured, proposal, state.task)
    mechanism = _mechanism(structured, rules)
    mechanism.update(version=VERSION, evidence_bindings=bindings)
    if not mechanism["comparisons"] and bindings and all(row["status"] != "matched" for row in bindings.values()):
        mechanism["reason"] = "Decision evidence has a mismatched or unknown public option scope."
    view = state.view()
    for row in view["sources"]:
        row.pop("text")
    simulation = {"branches": mechanism["branches"], "probabilities": None}
    return {
        "state": view, "structured": structured, "mechanism": mechanism,
        "sim": simulation, "sim_without_payoffs": simulation, "solver": {"status": "not_applicable"},
        "draft": check_draft(state, None, {}, structured),
        "execution": _render(mechanism, min(900, max(1, execution_limit))),
    }
