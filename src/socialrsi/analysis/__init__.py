"""Read-only offline analysis: run loading, conflict checks, statistics, and behavior attribution."""
from __future__ import annotations

from socialrsi.analysis.loader import (
    BatchValidationError,
    EpisodeConflictError,
    EpisodeLoadReport,
    load_episode_report,
    load_manifest,
    load_transcript_pair,
    load_valid_episodes,
    resolve_episode_artifact,
    resolve_legacy_run,
    transcript_folder,
)
from socialrsi.analysis.stats import (
    paired_contingency,
    scenario_cluster_summary,
)

__all__ = [
    "BatchValidationError",
    "EXTRA_PAIRS",
    "EpisodeConflictError",
    "EpisodeLoadReport",
    "NOTE_COUNTERS",
    "PRIMARY_COMPARISON",
    "analyze_ablation_batches",
    "analyze_social60_batches",
    "initiative_comparison",
    "initiative_type",
    "load_episode_report",
    "load_manifest",
    "load_transcript_pair",
    "load_valid_episodes",
    "note_metrics",
    "paired_contingency",
    "pre_elicitation_behavior",
    "resolve_episode_artifact",
    "resolve_legacy_run",
    "scenario_cluster_summary",
    "skill_interactions",
    "social_interaction_summary",
    "summary",
    "transcript_folder",
    "workspace_comparisons",
]


def __getattr__(name: str):
    """Load the CI and interactive adapters only when a behavior helper is used."""
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from socialrsi.analysis import workspace_behavior

    value = getattr(workspace_behavior, name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))
