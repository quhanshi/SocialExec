"""Unified functional facade for preliminary experiments (Phases 1-4)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from socialrsi.adapters.benchmarks.static import STATIC_BENCHMARK_ADAPTERS
from socialrsi.experiments.preliminary_interactive import (
    preview_interactive,
    run_controlled_interactive_episode,
    summarize_interactive_run,
)
from socialrsi.experiments.preliminary_memory import (
    compare_fixed_vs_auto_memory,
    preview_memory,
    summarize_memory_run,
)
from socialrsi.experiments.preliminary_static import (
    preview_static,
    run_static_with_predictor,
    summarize_static_run,
)
from socialrsi.experiments.preliminary_tool_access import (
    preview_tool_access,
    summarize_tool_access_records,
    summarize_tool_access_run,
)
from socialrsi.experiments.registry import ROOT, lookup_experiment

# Backwards-compatible alias
preview_static_experiment = preview_static


def list_preliminary_experiments(root: Path = ROOT) -> list[dict[str, Any]]:
    """Return metadata records for all four preliminary experiments (Phases 1-4)."""
    ids = (
        "preliminary/static",
        "preliminary/interactive",
        "preliminary/tool_access",
        "preliminary/memory",
    )
    return [lookup_experiment(eid, root=root).to_dict() for eid in ids]


__all__ = [
    "STATIC_BENCHMARK_ADAPTERS",
    "compare_fixed_vs_auto_memory",
    "list_preliminary_experiments",
    "preview_interactive",
    "preview_memory",
    "preview_static",
    "preview_static_experiment",
    "preview_tool_access",
    "run_controlled_interactive_episode",
    "run_static_with_predictor",
    "summarize_interactive_run",
    "summarize_memory_run",
    "summarize_static_run",
    "summarize_tool_access_records",
    "summarize_tool_access_run",
]
