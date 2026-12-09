"""SocialRSI Phase 12: executable negotiation state, candidate completion, sensitivity solver, and pre-submit guard."""

from socialrsi.phase12.analysis import analyze_phase12_results, summarize_arm_rows
from socialrsi.phase12.candidates import CandidateOption, complete_candidates
from socialrsi.phase12.driver import Phase12TurnDriver, Phase12TurnTrace
from socialrsi.phase12.runner import Phase12EpisodeTask, run_phase12_batch, run_single_phase12_task, setup_phase12_ci_env
from socialrsi.phase12.solver import solve_decision_feedback
from socialrsi.phase12.state import NegotiationState, ProtocolWindowState, ingest_visible_turn
from socialrsi.phase12.tools import Phase12Arm, Phase12Workspace, build_phase12_addendum, load_phase12_skill_text
from socialrsi.phase12.validator import build_fallback_message, validate_draft_submission, validate_final_answer

__all__ = [
    "CandidateOption",
    "NegotiationState",
    "Phase12Arm",
    "Phase12EpisodeTask",
    "Phase12TurnDriver",
    "Phase12TurnTrace",
    "Phase12Workspace",
    "ProtocolWindowState",
    "analyze_phase12_results",
    "build_fallback_message",
    "build_phase12_addendum",
    "complete_candidates",
    "ingest_visible_turn",
    "load_phase12_skill_text",
    "run_phase12_batch",
    "run_single_phase12_task",
    "setup_phase12_ci_env",
    "solve_decision_feedback",
    "summarize_arm_rows",
    "validate_draft_submission",
    "validate_final_answer",
]
