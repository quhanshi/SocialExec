"""Core domain data structures and protocols (zero benchmark/SDK/phase dependencies)."""
from __future__ import annotations

from socialrsi.core.models import (
    Action,
    BudgetPolicy,
    EpisodeResult,
    EpisodeTask,
    Event,
    ScenarioRef,
    SeatView,
    ToolCall,
    WorkspaceExecutor,
    WorkspaceLimits,
)

__all__ = [
    "Action",
    "BudgetPolicy",
    "EpisodeResult",
    "EpisodeTask",
    "Event",
    "ScenarioRef",
    "SeatView",
    "ToolCall",
    "WorkspaceExecutor",
    "WorkspaceLimits",
]
