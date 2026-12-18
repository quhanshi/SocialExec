"""Shared Interactive Benchmark Adapter contract for the 5 Social-ToM environments."""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from socialrsi.adapters.benchmarks.base import InteractiveBenchmarkAdapter
from socialrsi.core.models import Action, Event, SeatView


STANDARD_ERROR_CATEGORIES = frozenset({
    "ok",
    "empty_response",
    "json_parse_error",
    "schema_error",
    "illegal_action",
    "conservation_error",
    "validation_error",
    "runtime_error",
})


@runtime_checkable
class SocialTomAdapter(InteractiveBenchmarkAdapter, Protocol):
    """Unified multi-agent social-ToM interactive adapter contract.

    Enforces:
    - Host-side construction of seat-scoped ``SeatView`` without hidden state leakage.
    - Explicit causal turn progression via ``current_actor`` and ``advance_non_evaluated``.
    - Uniform action parsing, repair prompting, and error categorization across all arms.
    - Structured Hypothetical-Minds prediction schema & leak-free feedback extraction.
    - Independent raw-event score recomputation for offline auditing.
    """

    name: str
    owns_episode_loop: bool
    protocol_version: str

    def current_actor(self, state: Any) -> str | None: ...

    def evaluated_seat(self, state: Any) -> str: ...

    def legal_actions_spec(self, state: Any, seat_name: str) -> dict[str, Any]: ...

    def render_turn_prompt(self, state: Any, seat_name: str) -> tuple[str, list[dict[str, str]]]: ...

    def parse_action(self, state: Any, seat_name: str, raw_text: str) -> tuple[Action | None, str | None, str]: ...

    def format_repair_prompt(self, state: Any, seat_name: str, error_msg: str) -> str: ...

    def fallback_action(self, state: Any, seat_name: str, error_msg: str) -> Action | None: ...

    def advance_non_evaluated(self, state: Any, partner_controller: Any) -> list[Event]: ...

    def shell_projection(self, state: Any, seat_name: str, step: int) -> dict[str, Any]: ...

    def h_prediction_schema(self, state: Any = None) -> dict[str, Any]: ...

    def extract_observable_feedback(
        self,
        state: Any,
        seat_name: str,
        pending_prediction: dict[str, Any],
        actual_own_action: Action | None,
    ) -> dict[str, Any]: ...

    def recompute_score_from_events(
        self,
        events: list[dict[str, Any]],
        metadata: dict[str, Any],
    ) -> dict[str, Any]: ...


__all__ = [
    "STANDARD_ERROR_CATEGORIES",
    "SocialTomAdapter",
]
