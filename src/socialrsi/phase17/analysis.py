"""Compatibility facade: workspace behavior analysis moved to socialrsi.analysis.workspace_behavior."""
from __future__ import annotations

from socialrsi.analysis.workspace_behavior import (
    EXTRA_PAIRS,
    NOTE_COUNTERS,
    PRIMARY_COMPARISON,
    initiative_type,
    note_metrics,
    skill_interactions,
    workspace_comparisons,
)

__all__ = [
    "EXTRA_PAIRS",
    "NOTE_COUNTERS",
    "PRIMARY_COMPARISON",
    "initiative_type",
    "note_metrics",
    "skill_interactions",
    "workspace_comparisons",
]
