"""Benchmark adapter protocols for static and interactive evaluations."""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from socialrsi.benchmarks.base import BenchmarkAdapter, EvalItem, ParsedAnswer


@runtime_checkable
class StaticBenchmarkAdapter(BenchmarkAdapter, Protocol):
    """Lightweight single-turn benchmark interface (no fabricated multi-round loops)."""


@runtime_checkable
class InteractiveBenchmarkAdapter(Protocol):
    """Multi-turn interactive benchmark lifecycle interface."""

    name: str

    def load_scenario(self, path: str) -> tuple[dict[str, Any], dict[str, Any]]: ...


__all__ = [
    "BenchmarkAdapter",
    "EvalItem",
    "InteractiveBenchmarkAdapter",
    "ParsedAnswer",
    "StaticBenchmarkAdapter",
]
