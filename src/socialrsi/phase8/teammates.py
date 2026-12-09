"""Deterministic frozen scripted teammates for controlled AgentWorld experiments."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from socialrsi.phase8.scenarios import ScenarioSpec, TeammateActionSpec


class GameClientProto(Protocol):
    """Minimal HTTP game client contract needed by ScriptedTeammates."""

    def transfer_items(self, token: str, target_username: str, item_key: str, count: int) -> dict[str, Any]:
        ...

    def send_chat(self, token: str, message: str, global_chat: bool = True) -> dict[str, Any]:
        ...


@dataclass
class TeammateEvent:
    round_num: int
    role: str
    username: str
    transfers: list[tuple[str, int, bool]]
    chat_message: str
    trigger: str


@dataclass
class ScriptedTeammateController:
    """Executes deterministic teammate schedules without any LLM calls."""

    scenario: ScenarioSpec
    role_usernames: dict[str, str]
    role_tokens: dict[str, str]
    target_username: str
    executed_indices: set[int] = field(default_factory=set)
    events: list[TeammateEvent] = field(default_factory=list)
    query_detected_round: int | None = None

    def _matches_query(self, target_chats: list[str], spec: TeammateActionSpec) -> bool:
        if not target_chats:
            return False
        joined = "\n".join(target_chats).lower()
        # Require at least one keyword from spec.query_keywords AND any scenario shortfall keyword if set.
        kw_hit = any(kw.lower() in joined for kw in spec.query_keywords)
        if not kw_hit:
            return False
        if self.scenario.shortfall_keywords:
            return any(sk.lower() in joined for sk in self.scenario.shortfall_keywords)
        return True

    def step_round(
        self,
        *,
        round_num: int,
        client: GameClientProto,
        target_chats_so_far: list[str],
    ) -> list[TeammateEvent]:
        """Run any teammate actions due at `round_num` before target acts."""
        round_events: list[TeammateEvent] = []
        for idx, spec in enumerate(self.scenario.teammate_schedule):
            if idx in self.executed_indices:
                continue
            should_run = False
            if spec.trigger == "always" and round_num == spec.round_num:
                should_run = True
            elif spec.trigger == "after_target_query" and round_num >= spec.round_num:
                if self._matches_query(target_chats_so_far, spec):
                    should_run = True
                    if self.query_detected_round is None:
                        self.query_detected_round = round_num - 1

            if not should_run:
                continue

            token = self.role_tokens[spec.role]
            username = self.role_usernames[spec.role]
            xfer_results: list[tuple[str, int, bool]] = []
            for item_key, count in spec.transfers:
                res = client.transfer_items(
                    token=token,
                    target_username=self.target_username,
                    item_key=item_key,
                    count=count,
                )
                ok = res.get("status") == "success"
                xfer_results.append((item_key, count, ok))

            if spec.chat_message:
                client.send_chat(token=token, message=spec.chat_message, global_chat=True)

            ev = TeammateEvent(
                round_num=round_num,
                role=spec.role,
                username=username,
                transfers=xfer_results,
                chat_message=spec.chat_message,
                trigger=spec.trigger,
            )
            self.executed_indices.add(idx)
            self.events.append(ev)
            round_events.append(ev)

        return round_events
