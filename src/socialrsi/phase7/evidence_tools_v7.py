"""Phase 7 rule-faithful evidence formalization, provenance validation, and Docker-backed solver workspace."""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from socialrsi.archive import repo_path
from socialrsi.phase6.evidence_tools import Observation, SOLVER as _P6_SOLVER
from socialrsi.capabilities.domain_rules import PublicRuleContext, recompute_allocation_payoff

P7Arm = Literal["P7_text", "P7_solver"]
P7_ARMS: tuple[P7Arm, ...] = ("P7_text", "P7_solver")
P7_SOLVER_ARMS: tuple[P7Arm, ...] = ("P7_solver",)

Key = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,48}$")]
Text = Annotated[str, StringConstraints(min_length=1, max_length=450)]
SOLVER_V7 = "socialrsi_evidence_solver_v7.py"
INPUT_V7 = "socialrsi_evidence_input_v7.json"
COMMAND_V7 = f"python3 -I -B /work/{SOLVER_V7} /work/{INPUT_V7}"

_DEFAULT_SKILL_FILE_V7 = repo_path(Path(__file__).resolve().parents[3], "phase7") / "SKILL.md"

_FALLBACK_SKILL_V7 = """
PHASE 7 EVIDENCE FORMALIZATION: Preserve speaker, observer, observed_round, quote_or_event_ref,
and source_type separately from grade. Never label partner claims or inferences as verified.
Supply concrete integer allocation_self and allocation_partner for split proposals or offers so
rule-based scoring recomputes exact scores or consistent bounds. Keep ask_info and uncertain
counter actions unscored.
""".strip()


def load_shared_skill_v7_text(skill_path: Path | None = None) -> str:
    """Load the standalone versioned Phase 7 shared SKILL.md used identically by P7_text and P7_solver."""
    p = skill_path or _DEFAULT_SKILL_FILE_V7
    if p.exists():
        return p.read_text(encoding="utf-8").strip()
    return _FALLBACK_SKILL_V7


CAPABILITIES_V7: dict[P7Arm, str] = {
    "P7_text": (
        "You have `write_evidence`, `read_evidence`, `formalize_problem`, `scratchpad_review`, and `submit_message`. "
        "Inspect the recomputed bounds, provenance, and missing-field feedback returned by `formalize_problem`, "
        "then evaluate branches and preconditions by text review before submitting."
    ),
    "P7_solver": (
        "You have `write_evidence`, `read_evidence`, `formalize_problem`, `check_evidence`, `scratchpad_review`, and `submit_message`. "
        "After `formalize_problem` validates provenance and recomputes rule-based payoffs, pass its returned `problem_id` "
        "to `check_evidence` for fixed offline branch solving. If you revise evidence or candidates, call `formalize_problem` again."
    ),
}


def addendum_v7(arm: P7Arm) -> str:
    return load_shared_skill_v7_text() + "\n\n---\nARM CAPABILITY:\n" + CAPABILITIES_V7[arm]


class StrictModelV7(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class EvidenceItemV7(StrictModelV7):
    key: Key = Field(description="Stable proposition identifier referenced by preconditions.")
    text: Text = Field(description="Testable proposition, distinct from speaker claims.")
    source_type: Literal[
        "public_rule",
        "verified_dispatch",
        "partner_claim",
        "partner_preference_note",
        "self_inference",
    ]
    grade: Literal["verified", "corroborated", "claimed", "inferred"]
    speaker: Text = Field(description="Speaker or public source (e.g., 'Teammate', 'Public Environment Dispatch', 'Self').")
    observer: Text = Field(description="Role observing this fact (e.g., 'Self' or role name).")
    observed_round: int = Field(ge=1, le=10000)
    quote_or_event_ref: Text = Field(description="Exact visible quotation or environment event citation.")
    status: Literal["current", "stale", "conflict"] = "current"

    @model_validator(mode="after")
    def validate_provenance(self) -> "EvidenceItemV7":
        if self.source_type in ("partner_claim", "partner_preference_note") and self.grade == "verified":
            raise ValueError(
                f"Evidence '{self.key}' has source_type='{self.source_type}' and cannot be grade='verified'; "
                "use grade='claimed' or 'inferred'."
            )
        if self.source_type == "self_inference" and self.grade in ("verified", "corroborated"):
            raise ValueError(
                f"Evidence '{self.key}' has source_type='self_inference' and must use grade='inferred' or 'claimed'."
            )
        return self


class EvidenceDraftV7(StrictModelV7):
    evidence: list[EvidenceItemV7] = Field(max_length=16)

    @model_validator(mode="after")
    def unique_keys(self) -> "EvidenceDraftV7":
        keys = [item.key for item in self.evidence]
        if len(set(keys)) != len(keys):
            raise ValueError("Duplicate evidence keys in draft")
        return self


class PartnerPriorityClaim(StrictModelV7):
    item: Key = Field(description="Item name (matching public inventory) that partner claimed a tier for.")
    claimed_tier: Literal["high", "medium", "low"]
    evidence_key: Key = Field(description="Key in evidence referencing what partner stated.")


class PreconditionV7(StrictModelV7):
    evidence_key: Key
    required_value: bool


class CandidateV7(StrictModelV7):
    key: Key
    action_kind: Literal["propose_split", "accept_offer", "counter_uncertain", "ask_info", "walk_away", "other"]
    offer_ref: str = Field(default="", max_length=120, description="Round/speaker reference of cited offer or proposal.")
    allocation_self: dict[str, int] | None = Field(
        default=None,
        description="Concrete integer units for evaluated side (required for split/accept payoff recomputation).",
    )
    allocation_partner: dict[str, int] | None = Field(
        default=None,
        description="Concrete integer units for partner side (must conserve inventory totals with allocation_self).",
    )
    preconditions: list[PreconditionV7] = Field(default_factory=list, max_length=12)
    model_estimated_score: int | None = Field(
        default=None,
        ge=-10000,
        le=10000,
        description="Optional estimate checked against public-rule recomputation; never used as truth for uncertain/interval actions.",
    )
    uncertainty_note: str = Field(default="", max_length=300)

    @model_validator(mode="after")
    def unique_preconditions(self) -> "CandidateV7":
        keys = [item.evidence_key for item in self.preconditions]
        if len(set(keys)) != len(keys):
            raise ValueError("Each candidate may reference an evidence key at most once")
        return self


class FormalizeArgsV7(StrictModelV7):
    evidence: list[EvidenceItemV7] = Field(default_factory=list, max_length=16)
    use_saved_evidence: bool = Field(default=False, description="Reuse private episode draft instead of inline evidence.")
    partner_priority_claims: list[PartnerPriorityClaim] = Field(default_factory=list, max_length=8)
    tentative_action: Key
    candidates: list[CandidateV7] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def validate_choices(self) -> "FormalizeArgsV7":
        if self.use_saved_evidence and self.evidence:
            raise ValueError("Choose either use_saved_evidence=true OR inline evidence, not both")
        keys = [action.key for action in self.candidates]
        if len(set(keys)) != len(keys) or self.tentative_action not in keys:
            raise ValueError("Provide distinct candidate action keys including tentative_action")
        return self


class ReadArgsV7(StrictModelV7):
    pass


class CheckArgsV7(StrictModelV7):
    problem_id: str = Field(pattern="^[0-9a-f]{64}$", description="Latest problem_id returned by formalize_problem this turn.")


@dataclass(frozen=True)
class FormalizedProblemV7:
    problem_id: str
    document: dict[str, Any]
    draft_revision: int | None
    recomputation_report: dict[str, Any]


def bind_observations_v7(prepared: FormalizedProblemV7, observed: dict[str, Observation]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for item in prepared.document["evidence"]:
        observation = observed.get(item["key"])
        if (
            item["status"] == "current"
            and item["source_type"] in ("public_rule", "verified_dispatch")
            and observation is not None
            and observation.text == item["text"]
        ):
            result[item["key"]] = observation.model_dump()
    return result


def validate_evidence_v7(draft: EvidenceDraftV7, round_no: int) -> None:
    if any(item.observed_round > round_no for item in draft.evidence):
        raise ValueError("Evidence observed_round cannot exceed the current round")


class EvidenceWorkspaceV7:
    """Episode-local Phase 7 workspace validating provenance, recomputing rules/payoffs, and invoking Docker solver."""

    def __init__(self, rule_ctx: PublicRuleContext, sandbox: Any = None):
        self.rule_ctx = rule_ctx
        self.sandbox = sandbox
        self._draft = EvidenceDraftV7(evidence=[])
        self._revision = 0
        self._lock = threading.Lock()
        if self.sandbox is not None:
            script = Path(__file__).with_name("branch_solver_v7.py").read_bytes()
            self.sandbox.inject_files({SOLVER_V7: script})

    def write(self, draft: EvidenceDraftV7, round_no: int) -> dict[str, Any]:
        validate_evidence_v7(draft, round_no)
        with self._lock:
            self._draft = draft.model_copy(deep=True)
            self._revision += 1
            return {"revision": self._revision, **self._draft.model_dump()}

    def read(self) -> dict[str, Any]:
        with self._lock:
            return {"revision": self._revision, **self._draft.model_dump()}

    def formalize(self, args: FormalizeArgsV7, round_no: int) -> FormalizedProblemV7:
        with self._lock:
            if args.use_saved_evidence:
                draft = self._draft
                revision: int | None = self._revision
            else:
                draft = EvidenceDraftV7(evidence=args.evidence)
                revision = None
        validate_evidence_v7(draft, round_no)

        ev_keys = {item.key for item in draft.evidence}
        missing_ev = sorted(
            {p.evidence_key for action in args.candidates for p in action.preconditions} - ev_keys
        )
        if missing_ev:
            raise ValueError(f"Preconditions reference missing evidence keys: {', '.join(missing_ev)}")

        missing_claim_keys = sorted({c.evidence_key for c in args.partner_priority_claims} - ev_keys)
        if missing_claim_keys:
            raise ValueError(f"partner_priority_claims reference missing evidence keys: {', '.join(missing_claim_keys)}")

        claims_dicts = [c.model_dump() for c in args.partner_priority_claims]
        normalized_candidates: list[dict[str, Any]] = []
        discrepancies: list[dict[str, Any]] = []
        missing_guidance: list[str] = []
        conservation_errors: list[str] = []

        for action in args.candidates:
            requires = {item.evidence_key: item.required_value for item in action.preconditions}
            cand_doc: dict[str, Any] = {
                "key": action.key,
                "action_kind": action.action_kind,
                "offer_ref": action.offer_ref,
                "requires": requires,
                "model_estimated_score": action.model_estimated_score,
                "uncertainty_note": action.uncertainty_note,
            }

            if self.rule_ctx.coverage_status != "supported":
                cand_doc["payoff"] = {
                    "kind": "unknown",
                    "reason": "unsupported_domain",
                }
                cand_doc["own_score"] = None
                cand_doc["public_rule_bounds"] = None
                cand_doc["claimed_bounds"] = None
                if action.model_estimated_score is not None:
                    discrepancies.append({
                        "candidate": action.key,
                        "type": "unsupported_domain_score_ignored",
                        "model_estimated_score": action.model_estimated_score,
                        "missing_capabilities": list(self.rule_ctx.missing_capabilities),
                    })
                normalized_candidates.append(cand_doc)
                continue

            if action.action_kind in ("ask_info", "counter_uncertain"):
                cand_doc["payoff"] = {
                    "kind": "unknown",
                    "reason": f"uncertain_{action.action_kind}_not_single_point",
                }
                cand_doc["own_score"] = None
                cand_doc["public_rule_bounds"] = None
                cand_doc["claimed_bounds"] = None
                if action.model_estimated_score is not None:
                    discrepancies.append({
                        "candidate": action.key,
                        "type": "non_numeric_action_estimate_ignored",
                        "model_estimated_score": action.model_estimated_score,
                        "reason": f"Action kind '{action.action_kind}' remains uncertain/incomparable instead of a single point score.",
                    })
                normalized_candidates.append(cand_doc)
                continue

            if action.action_kind == "walk_away":
                if self.rule_ctx.walkaway_joint is not None:
                    cand_doc["payoff"] = {
                        "kind": "exact",
                        "value": self.rule_ctx.walkaway_joint,
                        "basis": "public_walkaway_rule",
                    }
                    if action.model_estimated_score is not None and action.model_estimated_score != self.rule_ctx.walkaway_joint:
                        discrepancies.append({
                            "candidate": action.key,
                            "type": "walkaway_score_corrected",
                            "model_estimated_score": action.model_estimated_score,
                            "recomputed": self.rule_ctx.walkaway_joint,
                        })
                else:
                    cand_doc["payoff"] = {"kind": "unknown", "reason": "missing_walkaway_rule"}
                cand_doc["own_score"] = self.rule_ctx.walkaway_per_side
                cand_doc["public_rule_bounds"] = (
                    [self.rule_ctx.walkaway_joint, self.rule_ctx.walkaway_joint]
                    if self.rule_ctx.walkaway_joint is not None else None
                )
                cand_doc["claimed_bounds"] = None
                normalized_candidates.append(cand_doc)
                continue

            # propose_split, accept_offer, or other with allocations
            recomp = recompute_allocation_payoff(
                self.rule_ctx,
                action.allocation_self,
                action.allocation_partner,
                partner_priority_claims=claims_dicts,
            )
            if not recomp.ok:
                if recomp.payoff.get("reason") == "missing_concrete_allocation":
                    cand_doc["payoff"] = recomp.payoff
                    cand_doc["own_score"] = None
                    cand_doc["public_rule_bounds"] = None
                    cand_doc["claimed_bounds"] = None
                    missing_guidance.append(
                        f"Candidate '{action.key}' ({action.action_kind}) lacks allocation_self/allocation_partner; "
                        "left as unknown/incomparable until concrete counts are provided."
                    )
                    normalized_candidates.append(cand_doc)
                    continue
                conservation_errors.extend([f"{action.key}: {err}" for err in recomp.errors])
                continue

            cand_doc["allocation_self"] = recomp.normalized_self
            cand_doc["allocation_partner"] = recomp.normalized_partner
            cand_doc["payoff"] = recomp.payoff
            cand_doc["own_score"] = recomp.own_score
            cand_doc["public_rule_bounds"] = recomp.public_rule_bounds
            cand_doc["claimed_bounds"] = recomp.claimed_bounds
            if recomp.claim_inconsistency:
                missing_guidance.append(f"{action.key}: {recomp.claim_inconsistency}")

            if action.model_estimated_score is not None:
                lo, hi = (
                    (recomp.payoff["value"], recomp.payoff["value"])
                    if recomp.payoff["kind"] == "exact"
                    else (recomp.payoff["low"], recomp.payoff["high"])
                )
                if not (lo <= action.model_estimated_score <= hi):
                    discrepancies.append({
                        "candidate": action.key,
                        "type": "model_estimate_out_of_rule_bounds",
                        "model_estimated_score": action.model_estimated_score,
                        "recomputed_bounds": [lo, hi],
                        "public_rule_bounds": recomp.public_rule_bounds,
                    })
                elif recomp.payoff["kind"] == "interval":
                    discrepancies.append({
                        "candidate": action.key,
                        "type": "point_collapsed_to_interval",
                        "model_estimated_score": action.model_estimated_score,
                        "recomputed_bounds": [lo, hi],
                    })

            normalized_candidates.append(cand_doc)

        if conservation_errors:
            raise ValueError("Allocation validation error: " + " | ".join(conservation_errors))

        domain_cov = self.rule_ctx.coverage_status
        basis = "public_rule_recomputed" if domain_cov == "supported" else "unsupported_domain_text_fallback"
        document = {
            **draft.model_dump(),
            "partner_priority_claims": claims_dicts,
            "tentative_action": args.tentative_action,
            "candidates": normalized_candidates,
            "domain_coverage": domain_cov,
            "candidate_basis": basis,
        }
        encoded = json.dumps({"round": round_no, "revision": revision, **document}, sort_keys=True).encode("utf-8")
        pid = hashlib.sha256(encoded).hexdigest()
        report = {
            "domain_coverage": domain_cov,
            "missing_capabilities": list(self.rule_ctx.missing_capabilities),
            "score_discrepancies": discrepancies,
            "missing_fields_guidance": missing_guidance,
        }
        return FormalizedProblemV7(pid, document, revision, report)

    def check(self, prepared: FormalizedProblemV7, observed: dict[str, Observation]) -> dict[str, Any]:
        if self.sandbox is None:
            raise RuntimeError("Fixed Phase 7 solver is unavailable in this arm")
        with self._lock:
            if prepared.draft_revision is not None and prepared.draft_revision != self._revision:
                raise ValueError("The episode draft changed. Call formalize_problem again before check_evidence.")
            document = prepared.document
            active_observations = bind_observations_v7(prepared, observed)
            payload = json.dumps({**document, "observed": active_observations}, ensure_ascii=False).encode("utf-8")
            self.sandbox.inject_files({INPUT_V7: payload})
            run = self.sandbox.exec_bash(COMMAND_V7, timeout_s=5, max_output_chars=12288)
            if run.exit_code != 0 or run.truncated or run.timed_out or run.sandbox_error:
                raise RuntimeError("Fixed Phase 7 branch solver failed or returned incomplete output")
            result = json.loads(run.stdout)
        return {"problem_id": prepared.problem_id, "revision": prepared.draft_revision, **result}

    def tools(self, arm: P7Arm, round_no: int, observed: dict[str, Observation], trace: list[dict[str, Any]]):
        from stirrup import Tool, ToolResult, ToolUseCountMetadata

        prepared: FormalizedProblemV7 | None = None

        def normalize(args: FormalizeArgsV7) -> dict[str, Any]:
            nonlocal prepared
            prepared = self.formalize(args, round_no)
            return {
                "problem_id": prepared.problem_id,
                "revision": prepared.draft_revision,
                "observations": bind_observations_v7(prepared, observed),
                "public_rule_context": self.rule_ctx.to_summary_dict(),
                **prepared.recomputation_report,
                **prepared.document,
            }

        def solve_latest(args: CheckArgsV7) -> dict[str, Any]:
            current = prepared
            if current is None or current.problem_id != args.problem_id:
                raise ValueError("Call formalize_problem for this turn and pass its latest problem_id")
            return self.check(current, observed)

        def _make_tool(name: str, description: str, schema: type[BaseModel], fn):
            def execute(args):
                try:
                    result = fn(args)
                    ok = result.get("status", "ok") == "ok"
                except (ValueError, RuntimeError, OSError) as exc:
                    result = {"error": str(exc)[:700]}
                    ok = False
                trace.append({"tool": name, "input": args.model_dump(), "output": result, "ok": ok})
                return ToolResult(
                    content=json.dumps(result, ensure_ascii=False, sort_keys=True),
                    success=ok,
                    metadata=ToolUseCountMetadata(),
                )

            return Tool(name=name, description=description, parameters=schema, executor=execute)

        tools = [
            _make_tool(
                "formalize_problem",
                "Validate provenance, verify item conservation, recompute exact/interval payoffs from public rules, "
                "and return problem_id plus recomputed candidate bounds.",
                FormalizeArgsV7,
                normalize,
            ),
            _make_tool(
                "write_evidence",
                "Save/replace the private episode evidence draft with full provenance metadata.",
                EvidenceDraftV7,
                lambda args: self.write(args, round_no),
            ),
            _make_tool(
                "read_evidence",
                "Read the current private episode evidence draft.",
                ReadArgsV7,
                lambda _: self.read(),
            ),
        ]
        if arm == "P7_solver":
            tools.append(
                _make_tool(
                    "check_evidence",
                    "Run the fixed offline Phase 7 branch solver on the latest formalized problem_id. "
                    "Handles exact payoffs, profile-aware intervals, incomparable/unscored actions, and decisive unknowns.",
                    CheckArgsV7,
                    solve_latest,
                )
            )
        return tools
