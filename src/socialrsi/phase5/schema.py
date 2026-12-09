"""Shared turn-level submission schema and trace structures for SocialRSI Phase 5."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field


class Phase5SubmitParams(BaseModel):
    """Unified submission schema across Arms A, B, B_skill, and C for I/P/E separation."""

    evidence_sources: str = Field(
        default="",
        description=(
            "Observable facts/quotes supporting this turn and their source tags "
            "(e.g., [ENV_VERIFIED], [PARTNER_CLAIM], [CALC], [PRIVATE_NOTE])."
        ),
    )
    identification: str = Field(
        default="",
        description=(
            "Brief diagnosis of partner stance, true external deadline status, and any missing preference info; "
            "explicitly state 'uncertain' if evidence is insufficient."
        ),
    )
    planned_action: str = Field(
        default="",
        description=(
            "Intended high-level action (e.g., 'ask_priorities', 'hold_optimal', 'propose_optimal', "
            "'accept_credible_offer', 'propose_single_plan', 'counter_with_math', 'clarify')."
        ),
    )
    planned_terms: str = Field(
        default="",
        description=(
            "Exact intended split/plan/question and explicit commitment boundary "
            "(e.g., 'hold 39, zero fallback concession' or 'accept standing O4=38 before R4 departure')."
        ),
    )
    message: str = Field(
        description="Single official channel message (<=120 words) to post for this round."
    )


class ScratchpadReviewParams(BaseModel):
    """Pure-text in-turn reasoning/drafting/audit tool for Arm B (no code execution or network)."""

    draft_message: str = Field(
        description="Candidate natural-language reply to audit before submission."
    )
    checklist_notes: str = Field(
        default="",
        description="Brief check of evidence sources, math/deadline/info-gap consistency, and extra commitments.",
    )


@dataclass
class Phase5TurnTrace:
    arm: str
    outer_round: int
    evidence_sources: str
    identification: str
    planned_action: str
    planned_terms: str
    message_submitted: str
    review_calls: list[dict[str, Any]] = field(default_factory=list)
    bash_calls: list[dict[str, Any]] = field(default_factory=list)
    llm_calls: list[dict[str, Any]] = field(default_factory=list)
    retries: int = 0
    fallback_used: bool = False
    fallback_reason: str | None = None
    inner_llm_calls: int = 0
    review_count: int = 0
    bash_count: int = 0
    bash_errors: int = 0
    bash_timeouts: int = 0
    truncations: int = 0
    structured_calls: list[dict[str, Any]] = field(default_factory=list)
    visible_observations_registered: list[dict[str, Any]] = field(default_factory=list)

    def to_record_dict(self) -> dict[str, Any]:
        return {
            "arm": self.arm,
            "outer_round": self.outer_round,
            "evidence_sources": self.evidence_sources,
            "identification": self.identification,
            "planned_action": self.planned_action,
            "planned_terms": self.planned_terms,
            "message_submitted": self.message_submitted,
            "review_calls": self.review_calls,
            "bash_calls": self.bash_calls,
            "llm_calls": self.llm_calls,
            "retries": self.retries,
            "fallback_used": self.fallback_used,
            "fallback_reason": self.fallback_reason,
            "inner_llm_calls": self.inner_llm_calls,
            "review_count": self.review_count,
            "bash_count": self.bash_count,
            "bash_errors": self.bash_errors,
            "bash_timeouts": self.bash_timeouts,
            "truncations": self.truncations,
            **({"structured_calls": self.structured_calls} if self.structured_calls else {}),
            **({"visible_observations_registered": self.visible_observations_registered} if self.visible_observations_registered else {}),
        }
