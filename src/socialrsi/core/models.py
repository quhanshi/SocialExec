"""Minimal domain data structures and protocols for SocialExec.

This module sits at the bottom of the dependency hierarchy: it must never import
from benchmark adapters, model SDKs, Docker runners, analysis reports, or
historical ``phaseN`` packages.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class ScenarioRef:
    """Immutable reference to an evaluable benchmark scenario."""

    benchmark: str
    dimension: str
    scenario_id: str
    path: str
    environment: str = "static"
    version: str = "default"
    gate_path: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SeatView:
    """Seat-scoped visible observation passed to an agent.

    Never carries judge-private ground truth, hidden script triggers, or
    another seat's private workspace state.
    """

    seat_name: str
    round_no: int
    max_rounds: int
    visible_messages: tuple[dict[str, Any], ...] = ()
    visible_files: tuple[str, ...] = ()
    submit_available: bool = False
    extra_visible: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolCall:
    """Normalized model tool invocation."""

    call_id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Action:
    """Normalized public or private action taken during an episode."""

    kind: str  # e.g. "message", "native_tool", "private_tool", "publish", "submit"
    seat: str
    name: str
    payload: dict[str, Any] = field(default_factory=dict)
    round_no: int = 0
    step: int = 0


@dataclass(frozen=True)
class Event:
    """Structured event emitted during episode or workspace execution."""

    kind: str
    round_no: int = 0
    seat: str | None = None
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WorkspaceLimits:
    """Resource and safety limits for an isolated episode workspace."""

    docker_image: str = "socialrsi-bash:py312"
    allowed_extensions: tuple[str, ...] = (".py", ".md", ".json", ".txt", ".csv")
    max_file_bytes: int = 32768
    max_workspace_files: int = 24
    max_workspace_total_bytes: int = 131072
    max_tool_output_chars: int = 6000
    python_timeout_s: float = 10.0


@dataclass(frozen=True)
class BudgetPolicy:
    """Protocol-versioned execution and token budget policy enforced in live turn loops.

    - ``legacy_chat_v1``: preserves historical CI chat semantics (up to
      ``max_private_steps_per_turn`` model-reply turns where a single reply may
      contain multiple tool calls, followed by one text-only closing turn).
    - ``strict_tool_v2``: enforces per-call model, private-step, tool-execution,
      subcall, and cumulative token limits while reserving a final public reply.
    """

    protocol_version: str = "legacy_chat_v1"
    max_rounds: int | None = None
    max_private_steps_per_turn: int = 4
    max_model_calls_per_turn: int | None = None
    max_tool_calls_per_turn: int | None = None
    max_subcalls_per_turn: int | None = None
    max_tokens_per_call: int | None = None
    max_total_tokens_per_turn: int | None = None
    max_balance_drop: str | float | None = None
    reserve_public_closing: bool = True

    def __post_init__(self) -> None:
        if self.protocol_version not in ("legacy_chat_v1", "strict_tool_v2", "strict_forced_first_v1"):
            raise ValueError(f"Unknown budget protocol {self.protocol_version!r}")
        if self.protocol_version in ("strict_tool_v2", "strict_forced_first_v1"):
            for key in ("max_private_steps_per_turn", "max_model_calls_per_turn", "max_tool_calls_per_turn",
                        "max_subcalls_per_turn", "max_tokens_per_call", "max_total_tokens_per_turn"):
                value = getattr(self, key)
                minimum = int(key in ("max_model_calls_per_turn", "max_tokens_per_call", "max_total_tokens_per_turn"))
                if value is None and key != "max_private_steps_per_turn":
                    continue
                if type(value) is not int or value < minimum:
                    raise ValueError(f"Invalid strict budget {key}={value!r}")

    @property
    def is_strict(self) -> bool:
        return self.protocol_version in ("strict_tool_v2", "strict_forced_first_v1")
    notes: str = ""


@dataclass(frozen=True)
class EpisodeResult:
    """Normalized outcome of a single completed episode."""

    record_key: str
    benchmark: str
    scenario_id: str
    arm: str
    model: str
    seed: int
    passed: bool | None
    score_raw: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    metrics: dict[str, Any] = field(default_factory=dict)
    artifacts: dict[str, str] = field(default_factory=dict)


@runtime_checkable
class EpisodeTask(Protocol):
    """Minimal task contract consumed by the shared runtime controller."""

    @property
    def record_key(self) -> str: ...

    @property
    def model(self) -> str: ...


@runtime_checkable
class WorkspaceExecutor(Protocol):
    """Protocol for isolated code executors (e.g. Docker Python sandboxes)."""

    def execute(
        self,
        *,
        files: dict[str, bytes],
        code: str | None = None,
        script_path: str | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]: ...
