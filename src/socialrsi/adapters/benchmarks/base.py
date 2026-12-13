"""Benchmark adapter protocols for static and interactive evaluations."""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from socialrsi.benchmarks.base import BenchmarkAdapter, EvalItem, ParsedAnswer
from socialrsi.core.models import Action, SeatView


@runtime_checkable
class StaticBenchmarkAdapter(BenchmarkAdapter, Protocol):
    """Lightweight single-turn benchmark interface (no fabricated multi-round loops)."""


@runtime_checkable
class InteractiveBenchmarkAdapter(Protocol):
    """Multi-turn interactive benchmark lifecycle contract.

    Clarifies explicit ownership:
    - The adapter initializes environment state, constructs seat-scoped visible
      observations (never leaking hidden state or judge fields), executes public
      actions, checks termination, and computes official scores.
    - When ``owns_episode_loop`` is True (e.g. pinned external CI harness), the
      official harness drives the outer turn loop while delegating evaluated-seat
      turns through the shared agent loop.
    """

    name: str
    owns_episode_loop: bool

    def initialize(self, scenario_ref: Any, *, seed: int = 0) -> Any: ...

    def seat_view(self, state: Any, seat_name: str) -> SeatView: ...

    def execute_action(self, state: Any, action: Action) -> Any: ...

    def is_terminal(self, state: Any) -> bool: ...

    def score(self, state: Any) -> dict[str, Any]: ...


__all__ = [
    "BenchmarkAdapter",
    "EvalItem",
    "InteractiveBenchmarkAdapter",
    "ParsedAnswer",
    "StaticBenchmarkAdapter",
]
