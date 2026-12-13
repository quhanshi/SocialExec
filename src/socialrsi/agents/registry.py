"""Declarative capability/tool registry for pluggable agent tools and governed subcalls.

New tools (including same-model review or perspective simulation tools) can be
registered declaratively without modifying the shared chat loop, CI adapter,
runtime scheduler, or historical phase modules.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Any, Callable


class ToolBudgetExceededError(RuntimeError):
    """Raised when a tool invocation or subcall would exceed the active turn budget."""


@dataclass(frozen=True)
class ToolContext:
    """Seat-scoped visible execution context handed to registered tools.

    Strictly excludes partner private facts, hidden script triggers, judge fields,
    future messages, main-model internal reasoning, and environment write handles.
    """

    seat_name: str
    seat_role: str
    round_no: int
    max_rounds: int
    model: str
    reasoning_effort: str | None
    visible_messages: tuple[dict[str, Any], ...]
    turn_id: str
    tool_call_id: str
    invoke_submodel: Callable[..., dict[str, Any]]
    request_depth: int = 0
    allowed_targets: tuple[str, ...] = ()
    invocation_mode: str = "autonomous"
    extra_visible: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RegisteredTool:
    """Declarative definition of a pluggable private tool."""

    name: str
    definition: dict[str, Any]
    handler: Callable[[dict[str, Any], ToolContext], str | dict[str, Any]]
    interface_note: str = ""
    consumes_subcall: bool = False
    allowed_roles: tuple[str, ...] = ("evaluated",)
    # Bump for changes to a plugin's external dependencies or bound configuration.
    revision: str = "1"


class ToolRegistry:
    """Ordered registry of pluggable private tools scoped by seat role."""

    def __init__(self, tools: tuple[RegisteredTool, ...] = ()) -> None:
        self._tools: dict[str, RegisteredTool] = {}
        for item in tools:
            self.register(item)

    def register(self, tool: RegisteredTool) -> None:
        if not tool.name or tool.name != tool.definition.get("name"):
            raise ValueError(f"Tool name mismatch in registration: {tool.name!r}")
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool registration: {tool.name!r}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> RegisteredTool | None:
        return self._tools.get(name)

    def for_role(self, role: str) -> list[RegisteredTool]:
        return [t for t in self._tools.values() if role in t.allowed_roles]

    def definitions(self, role: str = "evaluated") -> list[dict[str, Any]]:
        return [dict(t.definition) for t in self.for_role(role)]

    def allowed_names(self, role: str = "evaluated") -> set[str]:
        return {t.name for t in self.for_role(role)}

    def interface_note(self, role: str = "evaluated") -> str:
        notes = [t.interface_note.strip() for t in self.for_role(role) if t.interface_note.strip()]
        return " ".join(notes)

    def manifest(self) -> list[dict[str, Any]]:
        """Preserve presentation order. Never serialize callable state or credentials."""
        return [
            {
                "name": t.name,
                "definition": deepcopy(t.definition),
                "interface_note": t.interface_note,
                "consumes_subcall": t.consumes_subcall,
                "allowed_roles": list(t.allowed_roles),
                "handler": (
                    f"{getattr(t.handler, '__module__', type(t.handler).__module__)}."
                    f"{getattr(t.handler, '__qualname__', type(t.handler).__qualname__)}"
                ),
                "revision": t.revision,
            }
            for t in self._tools.values()
        ]

    def clone(self) -> "ToolRegistry":
        return ToolRegistry(tuple(replace(t, definition=deepcopy(t.definition)) for t in self._tools.values()))
