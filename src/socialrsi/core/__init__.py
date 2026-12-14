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
from socialrsi.core.turn_protocol import (
    ActionBridgedPythonExecutor,
    ActionReceipt,
    ActionSpec,
    ScenarioTurnAdapter,
    TurnCodeSession,
    TurnDecision,
    TurnMethod,
    TurnObservation,
    TurnRuntimeServices,
)

__all__ = [
    "Action",
    "ActionBridgedPythonExecutor",
    "ActionReceipt",
    "ActionSpec",
    "BudgetPolicy",
    "EpisodeResult",
    "EpisodeTask",
    "Event",
    "ScenarioRef",
    "ScenarioTurnAdapter",
    "SeatView",
    "ToolCall",
    "TurnCodeSession",
    "TurnDecision",
    "TurnMethod",
    "TurnObservation",
    "TurnRuntimeServices",
    "WorkspaceExecutor",
    "WorkspaceLimits",
]
