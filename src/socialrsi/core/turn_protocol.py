"""Scenario-agnostic turn protocol contracts for pluggable decision methods.

This module sits in ``socialrsi.core``: it must depend only on Python's standard
library and ``socialrsi.core.models``, never on benchmark adapters, model SDKs,
Docker runners, analysis modules, or historical ``phaseN`` packages.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, Sequence, runtime_checkable

from socialrsi.core.models import Action, BudgetPolicy


@dataclass(frozen=True)
class ActionSpec:
    """Declarative specification of one public action exposed by a scenario adapter."""

    name: str
    description: str
    input_schema: dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}})
    ends_turn: bool = False
    ends_episode: bool = False


@dataclass(frozen=True)
class ActionReceipt:
    """Normalized execution receipt returned by a ScenarioTurnAdapter."""

    action: Action
    ok: bool
    output: str
    ended_turn: bool = False
    ended_episode: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TurnObservation:
    """Normalized seat-scoped visible observation for a single turn.

    Strictly excludes judge fields, hidden script triggers, future messages, and
    any other seat's private facts or workspace.
    """

    benchmark: str
    environment_kind: str
    seat_name: str
    seat_role: str
    round_no: int
    max_rounds: int
    system_prompt: str
    turn_prompt: str
    messages: tuple[dict[str, Any], ...] = ()
    visible_messages: tuple[dict[str, Any], ...] = ()
    visible_files: tuple[str, ...] = ()
    action_specs: tuple[ActionSpec, ...] = ()
    submit_available: bool = False
    is_solo: bool = False
    extra_visible: dict[str, Any] = field(default_factory=dict)

    @property
    def remaining_rounds(self) -> int:
        return max(0, int(self.max_rounds) - int(self.round_no))


@dataclass(frozen=True)
class TurnDecision:
    """Normalized outcome of running a TurnMethod on a single turn."""

    final_text: str
    posts: tuple[str, ...] = ()
    ended_episode: bool = False
    end_reason: str | None = None
    action_receipts: tuple[ActionReceipt, ...] = ()
    method_name: str = ""
    method_trace: list[dict[str, Any]] = field(default_factory=list)
    call_records: list[dict[str, Any]] = field(default_factory=list)
    budget: dict[str, Any] = field(default_factory=dict)
    total_cost_usd: float = 0.0
    steps_taken: int = 0
    step_limit_fallback: bool = False
    turn_id: str = ""


@runtime_checkable
class TurnCodeSession(Protocol):
    """Stateful per-turn isolated Python execution session for CodeAct."""

    def run_code(self, code: str, *, timeout_s: float | None = None) -> dict[str, Any]: ...

    def close(self) -> None: ...


@runtime_checkable
class ActionBridgedPythonExecutor(Protocol):
    """Isolated Python execution service supporting both oneshot scripts and bridged REPL sessions."""

    def execute_oneshot(
        self,
        *,
        code: str,
        files: dict[str, bytes] | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]: ...

    def open_session(
        self,
        *,
        action_specs: Sequence[ActionSpec],
        action_handler: Callable[[str, dict[str, Any]], dict[str, Any]],
        files: dict[str, bytes] | None = None,
        action_timeout_s: float = 120.0,
    ) -> TurnCodeSession: ...


@runtime_checkable
class ScenarioTurnAdapter(Protocol):
    """Scenario adapter boundary translating between an environment turn and TurnMethod."""

    benchmark: str
    environment_kind: str

    def observe(self) -> TurnObservation: ...

    def action_specs(self) -> tuple[ActionSpec, ...]: ...

    def execute_action(self, name: str, arguments: dict[str, Any]) -> ActionReceipt: ...

    def finalize_turn(self, decision: TurnDecision) -> Any: ...


@dataclass
class TurnRuntimeServices:
    """Injected runtime capabilities (model gateway, budgets, isolated Python, monitoring hooks)."""

    call_model: Callable[..., dict[str, Any]]
    model: str
    budget_policy: BudgetPolicy
    reasoning_effort: str | None = None
    call_kwargs: dict[str, Any] = field(default_factory=dict)
    python_executor: ActionBridgedPythonExecutor | None = None
    episode_state: dict[str, Any] = field(default_factory=dict)
    on_step: Callable[[int, int], None] | None = None
    on_activity: Callable[[str], Any] | None = None
    on_event: Callable[[dict[str, Any]], None] | None = None


@runtime_checkable
class TurnMethod(Protocol):
    """Scenario-agnostic turn decision method operating solely via ScenarioTurnAdapter."""

    name: str

    def manifest(self) -> dict[str, Any]: ...

    def run_turn(self, adapter: ScenarioTurnAdapter, services: TurnRuntimeServices) -> TurnDecision: ...


__all__ = [
    "ActionBridgedPythonExecutor",
    "ActionReceipt",
    "ActionSpec",
    "ScenarioTurnAdapter",
    "TurnCodeSession",
    "TurnDecision",
    "TurnMethod",
    "TurnObservation",
    "TurnRuntimeServices",
]
