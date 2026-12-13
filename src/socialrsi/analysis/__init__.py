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
from socialrsi.analysis.workspace_behavior import (
    EXTRA_PAIRS,
    NOTE_COUNTERS,
    PRIMARY_COMPARISON,
    analyze_ablation_batches,
    analyze_social60_batches,
    initiative_comparison,
    initiative_type,
    note_metrics,
    pre_elicitation_behavior,
    skill_interactions,
    social_interaction_summary,
    summary,
    workspace_comparisons,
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
