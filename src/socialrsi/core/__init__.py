"""Core domain data structures and protocols (zero benchmark/SDK/phase dependencies)."""
from __future__ import annotations

from socialrsi.core.models import (
    Action,
    AgentLoop,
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
    "AgentLoop",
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
