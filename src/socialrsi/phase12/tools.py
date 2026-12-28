"""SocialRSI Phase 12: frozen SKILL loader, 4-arm tool definitions, and workspace."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from socialrsi.archive import repo_path
from socialrsi.phase12.candidates import CandidateOption, complete_candidates
from socialrsi.phase12.solver import solve_decision_feedback
from socialrsi.phase12.state import NegotiationState, ingest_visible_turn
from socialrsi.phase12.validator import (
    ValidationResult,
    ValidatorMode,
    build_fallback_message,
    validate_draft_submission,
)
from socialrsi.capabilities.domain_rules import PublicRuleContext

Phase12Arm = Literal["P12_skill", "P12_state", "P12_solver", "P12_guard"]
PHASE12_ARMS: tuple[Phase12Arm, ...] = ("P12_skill", "P12_state", "P12_solver", "P12_guard")

_DEFAULT_SKILL_FILE = repo_path(Path(__file__).resolve().parents[3], "phase12") / "SKILL_P12.md"


def load_phase12_skill_text(skill_path: Path | None = None) -> str:
    p = skill_path or _DEFAULT_SKILL_FILE
    return p.read_text(encoding="utf-8").strip()


CAPABILITIES_P12: dict[Phase12Arm, str] = {
    "P12_skill": (
        "You have `scratchpad_review` (text-only self-check) and `submit_message`. "
        "Apply the protocol above using native dialogue and `scratchpad_review` before calling `submit_message`."
    ),
    "P12_state": (
        "You have `update_state` (sync visible state/protocol snapshot and record partner preference/offer semantics), "
        "`scratchpad_review`, and `submit_message`. "
        "Call `update_state` each round to inspect the verified protocol window, standing offers, and provenance before calling `submit_message`."
    ),
    "P12_solver": (
        "You have `update_state`, `analyze_options` (programmatic candidate completion + branch/dealability/sensitivity feedback), "
        "`scratchpad_review`, and `submit_message`. "
        "Call `update_state` and `analyze_options` before `submit_message`, and weigh the feedback using your own judgment."
    ),
    "P12_guard": (
        "You have `update_state`, `analyze_options`, `scratchpad_review`, and `submit_message` (with pre-submit commitment & rule validation). "
        "Call `update_state` and `analyze_options` first, then call `submit_message`. If `submit_message` flags a clear conflict, revise once cleanly."
    ),
}


def build_phase12_addendum(arm: Phase12Arm, skill_path: Path | None = None) -> str:
    return load_phase12_skill_text(skill_path) + "\n\n---\nARM CAPABILITY:\n" + CAPABILITIES_P12[arm]


class StrictP12Model(BaseModel):
    model_config = ConfigDict(strict=False, extra="forbid")


class PartnerPreferenceInput(StrictP12Model):
    item: str = Field(description="Item name matching public inventory.")
    claimed_tier: Literal["high", "medium", "low"]
    source_msg_id: str = Field(default="", description="Message ID (e.g. M1) where partner stated this.")


class PartnerOfferInput(StrictP12Model):
    allocation_self: dict[str, int] = Field(description="Units for your side in partner's offer.")
    allocation_partner: dict[str, int] = Field(description="Units for partner's side in partner's offer.")
    source_msg_id: str = Field(default="", description="Message ID (e.g. M1) containing this offer.")
    round_no: int | None = Field(default=None)


class UpdateStateParams(StrictP12Model):
    partner_preferences: list[PartnerPreferenceInput] = Field(default_factory=list, max_length=8)
    partner_offers: list[PartnerOfferInput] = Field(default_factory=list, max_length=6)
    notes: list[str] = Field(default_factory=list, max_length=6)


class ExtraCandidateInput(StrictP12Model):
    key: str = Field(max_length=64)
    action_kind: Literal["propose_split", "accept_offer", "ask_info", "walk_away", "other"]
    offer_ref: str = Field(default="", max_length=80)
    allocation_self: dict[str, int] | None = None
    allocation_partner: dict[str, int] | None = None
    notes: str = Field(default="", max_length=200)


class AnalyzeOptionsParams(StrictP12Model):
    extra_candidates: list[ExtraCandidateInput] = Field(default_factory=list, max_length=5)


class Phase12SubmitParams(StrictP12Model):
    evidence_sources: str = Field(
        default="",
        description="Key verified facts & partner claims with provenance ([ENV_VERIFIED] vs [PARTNER_CLAIM]).",
    )
    identification: str = Field(
        default="",
        description="Brief diagnosis of partner stance, preference completeness, and remaining reply turns / deadline.",
    )
    planned_action: str = Field(
        default="",
        description="Intended move (e.g., ask_priorities, hold_optimal, propose_optimal, accept_standing_offer, walk_away).",
    )
    planned_terms: str = Field(
        default="",
        description="Exact intended split/question and commitment boundary.",
    )
    cited_offer_id: str | None = Field(
        default=None,
        description="Standing partner offer_id being accepted, if planned_action accepts an offer.",
    )
    proposed_allocation_self: dict[str, int] | None = Field(
        default=None,
        description="Optional structured unit counts for your side matching your message.",
    )
    proposed_allocation_partner: dict[str, int] | None = Field(
        default=None,
        description="Optional structured unit counts for partner side matching your message.",
    )
    message: str = Field(description="Single official channel message (<=120 words) for this round.")


class Phase12Workspace:
    """Episode-scoped workspace orchestrating state, candidate completion, solver, and validator."""

    def __init__(self, *, arm: Phase12Arm, rule_ctx: PublicRuleContext | None = None) -> None:
        self.arm: Phase12Arm = arm
        self.rule_ctx: PublicRuleContext | None = rule_ctx
        self.semantic_memory: dict[str, Any] = {"partner_preferences": [], "partner_offers": [], "notes": []}
        self.last_state: NegotiationState | None = None
        self.last_candidates: list[CandidateOption] = []
        self.last_feedback: dict[str, Any] | None = None

    @property
    def validator_mode(self) -> ValidatorMode:
        if self.arm == "P12_guard":
            return "enforce"
        return "advisory"

    def refresh_state(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        round_no: int,
        updates: UpdateStateParams | None = None,
    ) -> NegotiationState:
        if updates is not None:
            for pref in updates.partner_preferences:
                # Replace any previous note for same item
                existing = [
                    p for p in self.semantic_memory["partner_preferences"]
                    if p["item"].lower() != pref.item.lower()
                ]
                existing.append(pref.model_dump())
                self.semantic_memory["partner_preferences"] = existing
            for off in updates.partner_offers:
                self.semantic_memory["partner_offers"].append(off.model_dump())
            for note in updates.notes:
                self.semantic_memory["notes"].append(note)

        state = ingest_visible_turn(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            round_no=round_no,
            rule_ctx=self.rule_ctx,
            semantic_updates=self.semantic_memory,
        )
        self.rule_ctx = state.rule_ctx
        self.last_state = state
        return state

    def run_solver(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        round_no: int,
        extra_candidates: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        state = self.refresh_state(system_prompt=system_prompt, user_prompt=user_prompt, round_no=round_no)
        cands = complete_candidates(state, model_candidates=extra_candidates)
        feedback = solve_decision_feedback(state, cands)
        self.last_candidates = cands
        self.last_feedback = feedback
        return feedback

    def validate_submission(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        round_no: int,
        params: Phase12SubmitParams,
        mode: ValidatorMode | None = None,
    ) -> ValidationResult:
        state = self.last_state or self.refresh_state(
            system_prompt=system_prompt, user_prompt=user_prompt, round_no=round_no
        )
        feedback = self.last_feedback
        if feedback is None and self.arm in ("P12_solver", "P12_guard"):
            feedback = self.run_solver(system_prompt=system_prompt, user_prompt=user_prompt, round_no=round_no)
        eff_mode = mode if mode is not None else self.validator_mode
        return validate_draft_submission(
            state=state,
            decision_feedback=feedback,
            draft_message=params.message,
            planned_action=params.planned_action,
            planned_terms=params.planned_terms,
            cited_offer_id=params.cited_offer_id,
            proposed_allocation_self=params.proposed_allocation_self,
            proposed_allocation_partner=params.proposed_allocation_partner,
            mode=eff_mode,
        )

    def make_fallback(
        self,
        *,
        params: Phase12SubmitParams,
        hard_conflicts: list[dict[str, str]],
    ) -> str:
        assert self.last_state is not None
        return build_fallback_message(
            state=self.last_state,
            decision_feedback=self.last_feedback,
            planned_action=params.planned_action,
            hard_conflicts=hard_conflicts,
        )
