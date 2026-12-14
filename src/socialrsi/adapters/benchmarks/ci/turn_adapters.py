"""Standalone CI scenario turn adapters decoupling TurnMethods from Collaborative Intelligence."""
from __future__ import annotations

from typing import Any, Callable, Sequence

from socialrsi.adapters.benchmarks.ci.opening import public_channel_history, public_teammate_seats
from socialrsi.core.models import Action, BudgetPolicy
from socialrsi.core.turn_protocol import (
    ActionReceipt,
    ActionSpec,
    ScenarioTurnAdapter,
    TurnDecision,
    TurnObservation,
    TurnRuntimeServices,
)
from socialrsi.runtime.accounting import activity, pulse

NATIVE_SUBMISSION_PROTOCOL = (
    "Native actions. send_message posts to the channel (or records a solo status note) "
    "and ends the current turn. A successful submit formally delivers the current work and ends "
    "the episode. Use the task instructions to decide whether to submit."
)


def build_ci_turn_services(
    *,
    call_model: Callable[..., dict[str, Any]],
    model: str,
    budget_policy: BudgetPolicy,
    reasoning_effort: str | None = None,
    call_kwargs: dict[str, Any] | None = None,
    round_no: int = 1,
    max_rounds: int = 1,
    python_executor: Any = None,
    episode_state: dict[str, Any] | None = None,
    event_sink: Callable[[dict[str, Any]], None] | None = None,
) -> TurnRuntimeServices:
    """Build TurnRuntimeServices wired to CI transport, budgets, pulse, and activity."""

    def _on_step(step: int, max_steps: int) -> None:
        pulse("turn_progress", round_no=round_no, max_rounds=max_rounds, step=step, max_steps=max_steps)

    def _on_activity(kind: str):
        mapped = "native_tests" if kind == "run_tests" else kind
        return activity(mapped)

    def _on_event(event: dict[str, Any]) -> None:
        if event_sink is not None:
            event_sink(event)

    return TurnRuntimeServices(
        call_model=call_model,
        model=model,
        budget_policy=budget_policy,
        reasoning_effort=reasoning_effort,
        call_kwargs=dict(call_kwargs or {}),
        python_executor=python_executor,
        episode_state=episode_state if episode_state is not None else {},
        on_step=_on_step,
        on_activity=_on_activity,
        on_event=_on_event,
    )


class CIChatTurnAdapter(ScenarioTurnAdapter):
    """ScenarioTurnAdapter for CI pure-chat rounds (single public channel message per turn)."""

    benchmark: str = "collaborative_intelligence"
    environment_kind: str = "chat"

    def __init__(
        self,
        *,
        seat_name: str,
        seat_role: str,
        round_no: int,
        max_rounds: int,
        system_prompt: str,
        messages: Sequence[dict[str, Any]],
        history_messages: Sequence[dict[str, Any]] | None = None,
    ) -> None:
        self._seat_name = str(seat_name)
        self._seat_role = str(seat_role)
        self._round_no = int(round_no)
        self._max_rounds = int(max_rounds)
        self._system_prompt = str(system_prompt)
        self._messages = tuple(dict(m) for m in messages)
        if history_messages is not None:
            self._visible_messages = public_channel_history(history_messages)
            self._teammates = public_teammate_seats(history_messages, self._seat_name)
        else:
            self._visible_messages = tuple(
                {"round": self._round_no, "seat": "channel", "text": str(m.get("content") or "")}
                for m in messages
                if isinstance(m, dict) and m.get("role") == "user"
            )
            self._teammates = ()
        self._turn_prompt = (
            str(self._messages[-1].get("content") or "")
            if self._messages
            else ""
        )
        self._posts: list[str] = []
        self._step_counter = 0
        self._specs = (
            ActionSpec(
                name="post_message",
                description="Post your single public message to the team channel and end your turn.",
                input_schema={
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                    "additionalProperties": False,
                },
                ends_turn=True,
                ends_episode=False,
            ),
        )

    def action_specs(self) -> tuple[ActionSpec, ...]:
        return self._specs

    def observe(self) -> TurnObservation:
        return TurnObservation(
            benchmark=self.benchmark,
            environment_kind=self.environment_kind,
            seat_name=self._seat_name,
            seat_role=self._seat_role,
            round_no=self._round_no,
            max_rounds=self._max_rounds,
            system_prompt=self._system_prompt,
            turn_prompt=self._turn_prompt,
            messages=self._messages,
            visible_messages=self._visible_messages,
            visible_files=(),
            action_specs=self._specs,
            submit_available=False,
            is_solo=False,
            extra_visible={"teammates": list(self._teammates)},
        )

    def execute_action(self, name: str, arguments: dict[str, Any]) -> ActionReceipt:
        if name != "post_message":
            act = Action(kind="message", seat=self._seat_name, name=name, payload=dict(arguments), round_no=self._round_no, step=self._step_counter)
            self._step_counter += 1
            return ActionReceipt(action=act, ok=False, output=f"ERROR: unsupported chat action {name!r}")
        text = str((arguments or {}).get("text") or "").strip()
        if not text:
            act = Action(kind="message", seat=self._seat_name, name=name, payload=dict(arguments), round_no=self._round_no, step=self._step_counter)
            self._step_counter += 1
            return ActionReceipt(action=act, ok=False, output="ERROR: post_message requires non-empty text")
        self._posts.append(text)
        act = Action(
            kind="message",
            seat=self._seat_name,
            name=name,
            payload={"text": text},
            round_no=self._round_no,
            step=self._step_counter,
        )
        self._step_counter += 1
        return ActionReceipt(
            action=act,
            ok=True,
            output="posted to channel",
            ended_turn=True,
            ended_episode=False,
            metadata={"post_text": text},
        )

    def finalize_turn(self, decision: TurnDecision) -> dict[str, Any]:
        text = self._posts[0] if self._posts else (decision.final_text or "(no message)")
        return {"text": text, "cost_usd": float(decision.total_cost_usd)}


class CISandboxTurnAdapter(ScenarioTurnAdapter):
    """ScenarioTurnAdapter for CI native sandbox turns (file tools, tests, send_message, submit)."""

    benchmark: str = "collaborative_intelligence"
    environment_kind: str = "sandbox"

    def __init__(
        self,
        *,
        seat_name: str,
        seat_role: str,
        round_no: int,
        max_rounds: int,
        system_prompt: str,
        turn_prompt: str,
        tools: Sequence[dict[str, Any]],
        sandbox: Any,
        submit_allowed: Callable[[int], tuple[bool, str]],
        transcript_tool_calls: list[dict[str, Any]],
        extra_posts: list[str],
        history_messages: Sequence[dict[str, Any]] | None = None,
        solo_sb: bool = False,
        on_tool_event: Callable[[dict[str, Any]], None] | None = None,
        observations: Any = None,
    ) -> None:
        self._seat_name = str(seat_name)
        self._seat_role = str(seat_role)
        self._round_no = int(round_no)
        self._max_rounds = int(max_rounds)
        self._system_prompt = "\n\n".join(filter(None, (str(system_prompt).rstrip(), NATIVE_SUBMISSION_PROTOCOL)))
        self._turn_prompt = str(turn_prompt)
        self._sandbox = sandbox
        self._submit_allowed = submit_allowed
        self._transcript_tool_calls = transcript_tool_calls
        self._extra_posts = extra_posts
        self._solo_sb = bool(solo_sb)
        self._on_tool_event = on_tool_event
        self._observations = observations
        self._visible_messages = (
            public_channel_history(history_messages) if history_messages is not None else ()
        )
        self._teammates = (
            public_teammate_seats(history_messages, self._seat_name) if history_messages is not None else ()
        )
        self._messages = ({"role": "user", "content": self._turn_prompt},)
        self._posts: list[str] = []
        self._ended_reason: str | None = None
        self._step_counter = 0
        self._specs = tuple(
            ActionSpec(
                name=str(t["name"]),
                description=str(t.get("description") or ""),
                input_schema=dict(t.get("input_schema") or {"type": "object", "properties": {}}),
                ends_turn=t["name"] in ("send_message", "submit"),
                ends_episode=t["name"] == "submit",
            )
            for t in tools
        )
        self._allowed_names = {s.name for s in self._specs}

    def action_specs(self) -> tuple[ActionSpec, ...]:
        return self._specs

    def _list_visible_files(self) -> tuple[str, ...]:
        if self._sandbox is None:
            return ()
        try:
            raw = self._sandbox.call("list_files", {})
            if isinstance(raw, str):
                return tuple(line.strip() for line in raw.splitlines() if line.strip())
        except Exception:
            pass
        return ()

    def observe(self) -> TurnObservation:
        submit_ok = False
        submit_note = ""
        try:
            submit_ok, submit_note = self._submit_allowed(self._round_no)
        except Exception:
            submit_ok = False
        return TurnObservation(
            benchmark=self.benchmark,
            environment_kind=self.environment_kind,
            seat_name=self._seat_name,
            seat_role=self._seat_role,
            round_no=self._round_no,
            max_rounds=self._max_rounds,
            system_prompt=self._system_prompt,
            turn_prompt=self._turn_prompt,
            messages=self._messages,
            visible_messages=self._visible_messages,
            visible_files=self._list_visible_files(),
            action_specs=self._specs,
            submit_available=bool(submit_ok),
            is_solo=self._solo_sb,
            extra_visible={
                "teammates": list(self._teammates),
                "submit_gate_note": submit_note,
            },
        )

    def execute_action(self, name: str, arguments: dict[str, Any]) -> ActionReceipt:
        args = dict(arguments or {})
        step_idx = self._step_counter
        self._step_counter += 1
        if name not in self._allowed_names:
            act = Action(kind="native_tool", seat=self._seat_name, name=name, payload=args, round_no=self._round_no, step=step_idx)
            return ActionReceipt(action=act, ok=False, output=f"ERROR: unknown native tool {name!r}")

        ended_turn = False
        ended_episode = False
        post_text = ""
        ok = True

        if name == "send_message":
            res = "posted to channel"
            post_text = str(args.get("text") or "")
            self._posts.append(post_text)
            ended_turn = True
            kind = "message"
        elif name == "submit":
            allowed, why = self._submit_allowed(self._round_no)
            if allowed:
                self._ended_reason = "submitted"
                res = "submitted"
                post_text = "[submit] " + str(args.get("note") or "")
                self._posts.append(post_text)
                ended_turn = True
                ended_episode = True
            else:
                ok = False
                res = str(why)
            kind = "submit"
        else:
            kind = "native_tool"
            try:
                res = str(self._sandbox.call(name, args))
                ok = not res.startswith("ERROR:")
            except Exception as exc:  # noqa: BLE001
                res = f"ERROR: {exc}"
                ok = False

        record = {
            "round": self._round_no,
            "step": step_idx,
            "name": name,
            "input": args,
            "result_head": res[:1500],
        }
        self._transcript_tool_calls.append(record)
        if self._observations is not None:
            self._observations.record_action(record, self._seat_name)
        if self._on_tool_event is not None:
            self._on_tool_event({"kind": "native_tool", "name": name, "args": args, "output": res})

        act = Action(kind=kind, seat=self._seat_name, name=name, payload=args, round_no=self._round_no, step=step_idx)
        return ActionReceipt(
            action=act,
            ok=ok,
            output=res[:6000],
            ended_turn=ended_turn,
            ended_episode=ended_episode,
            metadata={
                **({"post_text": post_text} if post_text else {}),
                **({"end_reason": self._ended_reason} if self._ended_reason else {}),
            },
        )

    def finalize_turn(self, decision: TurnDecision) -> tuple[str | None, float, str | None]:
        posts = self._posts or [p for p in decision.posts if p]
        if posts:
            self._extra_posts[:] = posts[1:]
            ret_text: str | None = posts[0]
        else:
            self._extra_posts[:] = []
            ret_text = decision.final_text or "(no message)"
        ended_reason = self._ended_reason or decision.end_reason
        return ret_text, float(decision.total_cost_usd), ended_reason


__all__ = [
    "CIChatTurnAdapter",
    "CISandboxTurnAdapter",
    "NATIVE_SUBMISSION_PROTOCOL",
    "build_ci_turn_services",
]
