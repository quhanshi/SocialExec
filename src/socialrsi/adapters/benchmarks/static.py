"""Static benchmark adapters (SimpleToM, ToMBench, Avalon) without fabricated turns."""
from __future__ import annotations

from socialrsi.benchmarks.avalon import AvalonAdapter
from socialrsi.benchmarks.simpletom import SimpleToMAdapter
from socialrsi.benchmarks.tombench import ToMBenchAdapter

STATIC_BENCHMARK_ADAPTERS = {
    "simpletom": SimpleToMAdapter,
    "tombench": ToMBenchAdapter,
    "avalon": AvalonAdapter,
}

__all__ = [
    "AvalonAdapter",
    "STATIC_BENCHMARK_ADAPTERS",
    "SimpleToMAdapter",
    "ToMBenchAdapter",
]
