"""Benchmark adapters for static and interactive evaluations."""
from __future__ import annotations

from socialrsi.adapters.benchmarks.base import (
    BenchmarkAdapter,
    EvalItem,
    InteractiveBenchmarkAdapter,
    ParsedAnswer,
    StaticBenchmarkAdapter,
)
from socialrsi.adapters.benchmarks.static import (
    STATIC_BENCHMARK_ADAPTERS,
    AvalonAdapter,
    SimpleToMAdapter,
    ToMBenchAdapter,
)

__all__ = [
    "AvalonAdapter",
    "BenchmarkAdapter",
    "EvalItem",
    "InteractiveBenchmarkAdapter",
    "ParsedAnswer",
    "STATIC_BENCHMARK_ADAPTERS",
    "SimpleToMAdapter",
    "StaticBenchmarkAdapter",
    "ToMBenchAdapter",
]
