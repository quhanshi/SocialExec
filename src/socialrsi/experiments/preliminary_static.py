"""Preliminary static cognition-vs-action experiment (SimpleToM, ToMBench, Avalon)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from socialrsi.adapters.benchmarks.static import STATIC_BENCHMARK_ADAPTERS
from socialrsi.core.models import ScenarioRef
from socialrsi.runtime.storage import read_jsonl

ROOT = Path(__file__).resolve().parents[3]


def preview_static(
    *,
    benchmark: str = "simpletom",
    prompt_mode: str = "baseline",
    tasks: list[str] | None = None,
    limit: int | None = 10,
    seed: int = 42,
    root: Path = ROOT,
) -> dict[str, Any]:
    """Zero-API preview of a static cognition/action benchmark using the lightweight static adapter."""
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
    return {
        "experiment_id": "preliminary/static",
        "legacy_phases": [1],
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


def run_static_with_predictor(
    *,
    benchmark: str = "simpletom",
    predictor: Callable[[Any], str],
    prompt_mode: str = "baseline",
    tasks: list[str] | None = None,
    limit: int | None = 5,
    seed: int = 42,
    adapter: Any = None,
) -> dict[str, Any]:
    """Run static items through predict -> parse -> score with a supplied model/fake predictor."""
    if adapter is None:
        name = benchmark.strip().lower()
        if name not in STATIC_BENCHMARK_ADAPTERS:
            raise ValueError(f"Unsupported static benchmark {benchmark!r}")
        adapter = STATIC_BENCHMARK_ADAPTERS[name]()
    items = adapter.load_items(prompt_mode=prompt_mode, tasks=tasks, limit=limit, seed=seed)
    records = []
    correct = 0
    for item in items:
        raw = predictor(item)
        parsed = adapter.parse_and_score(item, raw, api_ok=True)
        correct += int(parsed.is_correct)
        records.append(
            {
                "benchmark": item.benchmark,
                "sample_id": item.sample_id,
                "scenario_id": item.scenario_id,
                "task": item.task,
                "cognitive_role": item.cognitive_role,
                "gold_answer": item.gold_answer,
                "raw_response": raw,
                **parsed.to_dict(),
            }
        )
    return {
        "experiment_id": "preliminary/static",
        "benchmark": getattr(adapter, "name", benchmark),
        "total": len(records),
        "correct": correct,
        "accuracy": round(correct / len(records), 4) if records else None,
        "records": records,
    }


def summarize_static_run(path: Path | str) -> dict[str, Any]:
    """Read-only offline summary of static JSONL prediction results."""
    p = Path(path)
    files = sorted(p.rglob("*.jsonl")) if p.is_dir() else [p]
    rows = [r for f in files if f.is_file() for r in read_jsonl(f)]
    by_task: dict[str, dict[str, int]] = {}
    correct = 0
    for r in rows:
        ok = bool(r.get("is_correct"))
        correct += int(ok)
        task = str(r.get("task") or "unknown")
        bucket = by_task.setdefault(task, {"total": 0, "correct": 0})
        bucket["total"] += 1
        bucket["correct"] += int(ok)
    return {
        "experiment_id": "preliminary/static",
        "path": str(p),
        "files": len(files),
        "total": len(rows),
        "correct": correct,
        "accuracy": round(correct / len(rows), 4) if rows else None,
        "by_task": by_task,
    }
