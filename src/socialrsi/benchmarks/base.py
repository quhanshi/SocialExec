"""Common data structures and protocols for benchmark adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class EvalItem:
    """A single evaluable item within a benchmark."""

    benchmark: str
    sample_id: str
    scenario_id: str
    task: str  # e.g. mental_state, behavior, judgment, rules, Perspective-Taking, ...
    cognitive_role: str  # e.g. "cognition" | "prediction" | "judgment" | "action" | "rules"
    gold_answer: str
    messages: list[dict[str, str]]
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ParsedAnswer:
    """Result of parsing a raw model response."""

    predicted: str | None
    is_correct: bool
    parse_status: str  # "ok" | "unparseable" | "ambiguous" | "empty" | "api_error"
    parser_detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "predicted": self.predicted,
            "is_correct": self.is_correct,
            "parse_status": self.parse_status,
            "parser_detail": self.parser_detail,
        }


class BenchmarkAdapter(Protocol):
    """Protocol implemented by every benchmark adapter."""

    name: str

    def load_items(
        self,
        *,
        prompt_mode: str = "baseline",
        tasks: list[str] | None = None,
        limit: int | None = None,
        seed: int = 42,
        prior_predictions: dict[str, str | None] | None = None,
        options: dict[str, Any] | None = None,
    ) -> list[EvalItem]:
        """Build EvalItems for the requested mode/tasks/limit."""
        ...

    def parse_and_score(self, item: EvalItem, content: str | None, api_ok: bool = True) -> ParsedAnswer:
        """Parse and score a raw model completion for an EvalItem."""
        ...
