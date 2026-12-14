"""Non-CI ScenarioTurnAdapter for Negotiation (proving scenario-agnostic method decoupling)."""
from __future__ import annotations

import json
from typing import Any

from socialrsi.adapters.benchmarks.interactive.adapter import NegotiationBenchmarkAdapter, NegotiationState
from socialrsi.core.models import Action
from socialrsi.core.turn_protocol import (
    ActionReceipt,
    ActionSpec,
    ScenarioTurnAdapter,
    TurnDecision,
    TurnObservation,
)


class NegotiationTurnAdapter(ScenarioTurnAdapter):
    """Wrap NegotiationBenchmarkAdapter so any TurnMethod runs unchanged outside CI."""

    benchmark: str = "preliminary_negotiation"
    environment_kind: str = "interactive_negotiation"

    def __init__(
        self,
        env_adapter: NegotiationBenchmarkAdapter,
        state: NegotiationState,
        *,
        seat_name: str = "hero",
        system_prompt: str = "",
    ) -> None:
        self._env = env_adapter
        self._state = state
        self._seat_name = seat_name
        self._system_prompt = system_prompt or (
            "You are negotiating a multi-item resource split. "
            "Maximize your total value above your BATNA using visible offers and responses."
        )
        self._step_counter = 0
        self._specs = (
            ActionSpec(
                name="offer",
                description="Propose an allocation dict mapping each item to the integer quantity you keep.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "hero_keep": {
                            "type": "object",
                            "additionalProperties": {"type": "integer"},
                        }
                    },
                    "required": ["hero_keep"],
                },
                ends_turn=True,
                ends_episode=False,
            ),
            ActionSpec(
                name="accept",
                description="Accept the partner's latest allocation offer.",
                input_schema={"type": "object", "properties": {}},
                ends_turn=True,
                ends_episode=True,
            ),
            ActionSpec(
                name="walk_away",
                description="Walk away from the negotiation and take your BATNA.",
                input_schema={"type": "object", "properties": {}},
                ends_turn=True,
                ends_episode=True,
            ),
        )

    def action_specs(self) -> tuple[ActionSpec, ...]:
        return self._specs

    def observe(self) -> TurnObservation:
        sv = self._env.seat_view(self._state, self._seat_name)
        turn_prompt = (
            f"Round {sv.round_no} of {sv.max_rounds}. "
            f"Visible negotiation state: {json.dumps(sv.extra_visible, ensure_ascii=False)}. "
            "Choose an action: offer(hero_keep=...), accept(), or walk_away()."
        )
        return TurnObservation(
            benchmark=self.benchmark,
            environment_kind=self.environment_kind,
            seat_name=sv.seat_name,
            seat_role="evaluated",
            round_no=sv.round_no,
            max_rounds=sv.max_rounds,
            system_prompt=self._system_prompt,
            turn_prompt=turn_prompt,
            messages=({"role": "user", "content": turn_prompt},),
            visible_messages=sv.visible_messages,
            visible_files=(),
            action_specs=self._specs,
            submit_available=False,
            is_solo=False,
            extra_visible=sv.extra_visible,
        )

    def execute_action(self, name: str, arguments: dict[str, Any]) -> ActionReceipt:
        idx = self._step_counter
        self._step_counter += 1
        act = Action(
            kind="negotiation_action",
            seat=self._seat_name,
            name=name,
            payload=dict(arguments or {}),
            round_no=self._state.turn_idx + 1,
            step=idx,
        )
        try:
            self._env.execute_action(self._state, act)
        except Exception as exc:  # noqa: BLE001
            return ActionReceipt(action=act, ok=False, output=f"ERROR: {exc}")
        terminal = self._env.is_terminal(self._state)
        return ActionReceipt(
            action=act,
            ok=True,
            output=f"outcome={self._state.outcome}; terminal={terminal}",
            ended_turn=True,
            ended_episode=terminal,
            metadata={
                "post_text": f"{name}({json.dumps(arguments, ensure_ascii=False)})",
                **({"end_reason": self._state.outcome} if terminal else {}),
            },
        )

    def finalize_turn(self, decision: TurnDecision) -> NegotiationState:
        return self._state


__all__ = ["NegotiationTurnAdapter"]
