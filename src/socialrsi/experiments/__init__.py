"""Functional experiment definitions, registry, runners, and unified CLI."""
from __future__ import annotations

from socialrsi.experiments.registry import (
    ExperimentRecord,
    list_experiments,
    load_experiment_registry,
    lookup_experiment,
    resolve_experiment_run,
)

__all__ = [
    "ExperimentRecord",
    "list_experiments",
    "load_experiment_registry",
    "lookup_experiment",
    "resolve_experiment_run",
]
