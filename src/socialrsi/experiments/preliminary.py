"""Functional entrypoints for preliminary experiments (Phases 1-4).

Demonstrates that core, benchmark adapter, and configuration interfaces work
cleanly for static single-turn tasks and non-CI multi-turn games without being
coupled to Collaborative Intelligence (CI).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from socialrsi.adapters.benchmarks.static import STATIC_BENCHMARK_ADAPTERS
from socialrsi.core.models import ScenarioRef
from socialrsi.experiments.registry import ROOT, lookup_experiment


def preview_static_experiment(
    *,
    benchmark: str = "simpletom",
    prompt_mode: str = "baseline",
    tasks: list[str] | None = None,
    limit: int | None = 10,
    seed: int = 42,
    root: Path = ROOT,
) -> dict[str, Any]:
    """Zero-API preview of a static cognition/action benchmark using the static adapter."""
    name = benchmark.strip().lower()
    if name not in STATIC_BENCHMARK_ADAPTERS:
        raise ValueError(f"Unsupported static benchmark {benchmark!r}; choose from {sorted(STATIC_BENCHMARK_ADAPTERS)}")
    adapter = STATIC_BENCHMARK_ADAPTERS[name]()
    items = adapter.load_items(prompt_mode=prompt_mode, tasks=tasks, limit=limit, seed=seed)
    refs = [
        ScenarioRef(
            benchmark=item.benchmark,
            dimension=item.cognitive_role,
            scenario_id=item.scenario_id,
            path=f"{item.benchmark}/{item.sample_id}",
            environment="static",
            version=prompt_mode,
            metadata={"task": item.task},
        )
        for item in items
    ]
    task_counts: dict[str, int] = {}
    role_counts: dict[str, int] = {}
    for item in items:
        task_counts[item.task] = task_counts.get(item.task, 0) + 1
        role_counts[item.cognitive_role] = role_counts.get(item.cognitive_role, 0) + 1
    meta = lookup_experiment("preliminary/static", root=root)
    return {
        "experiment_id": meta.experiment_id,
        "legacy_phases": list(meta.legacy_phases),
        "benchmark": name,
        "environment": "static",
        "prompt_mode": prompt_mode,
        "seed": seed,
        "item_count": len(items),
        "by_task": task_counts,
        "by_cognitive_role": role_counts,
        "sample_refs": [
            {"scenario_id": r.scenario_id, "dimension": r.dimension, "path": r.path, "task": r.metadata["task"]}
            for r in refs[:10]
        ],
        "api_calls": 0,
    }


def list_preliminary_experiments(root: Path = ROOT) -> list[dict[str, Any]]:
    """Return metadata records for all four preliminary experiments (Phases 1-4)."""
    ids = (
        "preliminary/static",
        "preliminary/interactive",
        "preliminary/tool_access",
        "preliminary/memory",
    )
    return [lookup_experiment(eid, root=root).to_dict() for eid in ids]
