"""Benchmark-agnostic private-tool + single-public-post agent turn loop with protocol-versioned budgets."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any, Callable, Sequence
import uuid

from socialrsi.agents.registry import ToolBudgetExceededError, ToolContext, ToolRegistry
from socialrsi.core.models import BudgetPolicy

DEFAULT_CLOSING_PROMPT = (
    "No tool steps remain. Post your one channel message now in plain text, "
    "following the original turn instructions."
)


def _extract_tokens(response: dict[str, Any]) -> tuple[int, int, int]:
    usage = response.get("usage") or {}
    in_tok = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    out_tok = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
    reas_tok = int(usage.get("reasoning_tokens") or 0)
    return in_tok, out_tok, reas_tok


@dataclass
class TurnBudgetTracker:
    """Live per-turn budget accountant enforcing legacy_chat_v1 or strict_tool_v2 policies."""

    policy: BudgetPolicy
    model_calls: int = 0
    subcalls: int = 0
    private_steps: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float = 0.0
    step_limit_fallback: bool = False
    budget_rejections: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def record_model_response(self, response: dict[str, Any], *, is_subcall: bool = False) -> None:
        self.model_calls += 1
        if is_subcall:
            self.subcalls += 1
            self.private_steps += 1
        in_tok, out_tok, reas_tok = _extract_tokens(response)
        self.input_tokens += in_tok
        self.output_tokens += out_tok
        self.reasoning_tokens += reas_tok
        self.cost_usd += float(response.get("cost_usd") or 0.0)

    def can_continue_private_turn(self) -> bool:
        """Whether another tool-enabled main model call is allowed while reserving closing reply."""
        if self.private_steps >= self.policy.max_private_steps_per_turn:
            return False
        if self.policy.protocol_version == "legacy_chat_v1":
            return True
        if self.policy.max_model_calls_per_turn is not None:
            reserve = 1 if self.policy.reserve_public_closing else 0
            # Need at least 1 call for this turn + 1 reserved closing call if tools are used
            if self.model_calls + reserve >= self.policy.max_model_calls_per_turn:
                return False
        if self.policy.max_tool_calls_per_turn is not None and self.tool_calls >= self.policy.max_tool_calls_per_turn:
            return False
        if self.policy.max_total_tokens_per_turn is not None and self.total_tokens >= self.policy.max_total_tokens_per_turn:
            return False
        return True

    def check_subcall_budget(self) -> str | None:
        """Check whether launching a subcall fits within strict_tool_v2 limits (without re-counting tool_calls)."""
        if self.policy.protocol_version == "legacy_chat_v1":
            return None
        if self.policy.max_subcalls_per_turn is not None and self.subcalls + 1 > self.policy.max_subcalls_per_turn:
            return "subcall_budget_exceeded"
        if self.private_steps + 1 > self.policy.max_private_steps_per_turn:
            return "private_step_budget_exceeded"
        if self.policy.max_model_calls_per_turn is not None:
            reserve = 1 if self.policy.reserve_public_closing else 0
            if self.model_calls + 1 + reserve > self.policy.max_model_calls_per_turn:
                return "model_call_budget_exceeded"
        if self.policy.max_total_tokens_per_turn is not None and self.total_tokens >= self.policy.max_total_tokens_per_turn:
            return "token_budget_exceeded"
        return None

    def check_tool_execution(self, *, consumes_subcall: bool = False) -> str | None:
        """Return an error reason if executing this tool call would exceed strict_tool_v2 limits."""
        if self.policy.protocol_version == "legacy_chat_v1":
            return None
        if self.policy.max_tool_calls_per_turn is not None and self.tool_calls + 1 > self.policy.max_tool_calls_per_turn:
            return "tool_call_budget_exceeded"
        if consumes_subcall:
            return self.check_subcall_budget()
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol_version": self.policy.protocol_version,
            "model_calls": self.model_calls,
            "subcalls": self.subcalls,
            "private_steps": self.private_steps,
            "tool_calls": self.tool_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "total_tokens": self.total_tokens,
            "cost_usd": self.cost_usd,
            "step_limit_fallback": self.step_limit_fallback,
            "budget_rejections": self.budget_rejections,
        }


@dataclass
class ChatTurnOutcome:
    """Result of a single public chat turn with optional private tool steps."""

    response: dict[str, Any]
    total_cost_usd: float
    steps_taken: int
    step_limit_fallback: bool
    tool_events: list[dict[str, Any]]
    budget: dict[str, Any] = field(default_factory=dict)
    subcall_records: list[dict[str, Any]] = field(default_factory=list)
    turn_id: str = ""


def _serialize_tool_output(raw: str | dict[str, Any]) -> str:
    if isinstance(raw, str):
        return raw
    return json.dumps(raw, ensure_ascii=False)


def run_private_chat_turn(
    *,
    call_model: Callable[..., dict[str, Any]],
    model: str,
    system: str,
    messages: Sequence[dict[str, Any]],
    tools: Sequence[dict[str, Any]],
    allowed_tool_names: set[str],
    dispatch_tool: Callable[[str, dict[str, Any]], str],
    max_private_steps: int = 4,
    budget_policy: BudgetPolicy | None = None,
    extra_registry: ToolRegistry | None = None,
    seat_name: str = "evaluated",
    seat_role: str = "evaluated",
    round_no: int = 1,
    max_rounds: int = 1,
    reasoning_effort: str | None = None,
    visible_messages: Sequence[dict[str, Any]] = (),
    closing_prompt: str = DEFAULT_CLOSING_PROMPT,
    on_step: Callable[[int, int], None] | None = None,
    on_tool_event: Callable[[dict[str, Any]], None] | None = None,
    on_subcall_event: Callable[[dict[str, Any]], None] | None = None,
    call_kwargs: dict[str, Any] | None = None,
) -> ChatTurnOutcome:
    """Execute bounded private tool steps before emitting one public plain-text reply.

    - Supports both ``legacy_chat_v1`` (exact historical Phase 17 behavior) and
      ``strict_tool_v2`` (per-tool, per-subcall, and per-token budgets).
    - Pluggable tools registered in ``extra_registry`` run through the same loop,
      authorization checks, and budget accounting without modifying this function.
    - Private tool history and subcall contexts never enter the public channel.
    """
    policy = budget_policy or BudgetPolicy(
        protocol_version="legacy_chat_v1",
        max_private_steps_per_turn=max_private_steps,
    )
    tracker = TurnBudgetTracker(policy=policy)
    turn_id = uuid.uuid4().hex[:12]
    convo = list(messages)
    events: list[dict[str, Any]] = []
    subcall_records: list[dict[str, Any]] = []
    extra = dict(call_kwargs or {})

    # Merge registered extra tools allowed for this seat role (none for legacy experiments).
    extra_defs = extra_registry.definitions(seat_role) if extra_registry is not None else []
    extra_allowed = extra_registry.allowed_names(seat_role) if extra_registry is not None else set()
    all_tools = [*list(tools), *extra_defs]
    all_allowed = set(allowed_tool_names) | extra_allowed
    max_steps_display = policy.max_private_steps_per_turn + 1

    # Snapshot strictly public visible messages for subcall context isolation
    public_visible = tuple(
        {k: m[k] for k in ("round", "seat", "text") if k in m}
        for m in visible_messages
        if isinstance(m, dict)
    )

    loop_step = 0
    while True:
        if on_step is not None:
            on_step(loop_step, max_steps_display)
        closing = (not all_tools) or (not tracker.can_continue_private_turn())
        if closing and loop_step > 0:
            tracker.step_limit_fallback = True
            convo.append({"role": "user", "content": closing_prompt})
        elif closing and loop_step == 0 and all_tools:
            # Budget already disallows private steps before step 0: go straight to public post
            tracker.step_limit_fallback = True

        req_kwargs = dict(extra)
        if policy.max_tokens_per_call is not None:
            req_kwargs["max_tokens"] = min(int(req_kwargs.get("max_tokens", policy.max_tokens_per_call)), policy.max_tokens_per_call)

        out = call_model(model, system, convo, tools=None if closing else all_tools, **req_kwargs)
        tracker.record_model_response(out, is_subcall=False)
        calls = out.get("tool_calls")
        if not calls:
            return ChatTurnOutcome(
                response={**out, "cost_usd": tracker.cost_usd},
                total_cost_usd=tracker.cost_usd,
                steps_taken=loop_step,
                step_limit_fallback=tracker.step_limit_fallback,
                tool_events=events,
                budget=tracker.to_dict(),
                subcall_records=subcall_records,
                turn_id=turn_id,
            )
        if closing:
            raise RuntimeError("Unexpected tool call on a text-only chat response")

        # Main model chose tool calls -> consumes 1 private step.
        tracker.private_steps += 1
        convo.append({"role": "assistant", "content": out.get("text", ""), "tool_calls": calls})
        results = []

        for tc in calls:
            tc_id = str(tc["id"])
            name, args = tc["name"], tc["input"]
            reg_tool = extra_registry.get(name) if extra_registry is not None else None
            consumes_subcall = bool(reg_tool.consumes_subcall) if reg_tool is not None else False

            if name not in all_allowed:
                result = "ERROR: unavailable private tool"
            else:
                reason = tracker.check_tool_execution(consumes_subcall=consumes_subcall)
                if reason is not None:
                    tracker.budget_rejections += 1
                    result = json.dumps(
                        {
                            "ok": False,
                            "tool_call_id": tc_id,
                            "error": f"Budget exceeded ({reason}); post your public message or use remaining allowance.",
                            "reason": reason,
                        },
                        ensure_ascii=False,
                    )
                elif reg_tool is not None:
                    tracker.tool_calls += 1

                    def _make_subcall_fn(parent_tc_id: str, tool_name: str):
                        sub_invoked = {"count": 0}

                        def _invoke_submodel(
                            *,
                            sub_system: str,
                            sub_messages: Sequence[dict[str, Any]],
                            max_tokens: int | None = None,
                            purpose: str = "",
                        ) -> dict[str, Any]:
                            if sub_invoked["count"] >= 1:
                                raise ToolBudgetExceededError("Parallel or nested subcalls within one tool call are forbidden")
                            check_reason = tracker.check_subcall_budget()
                            if check_reason is not None:
                                raise ToolBudgetExceededError(check_reason)
                            sub_invoked["count"] += 1
                            sub_kwargs = dict(extra)
                            base_tag = str(sub_kwargs.get("tag") or f"{seat_name}/r{round_no}")
                            sub_kwargs["tag"] = f"{base_tag}/subcall/{tool_name}/{parent_tc_id}"
                            if max_tokens is not None:
                                sub_kwargs["max_tokens"] = max_tokens
                            elif policy.max_tokens_per_call is not None:
                                sub_kwargs["max_tokens"] = min(
                                    int(sub_kwargs.get("max_tokens", policy.max_tokens_per_call)),
                                    policy.max_tokens_per_call,
                                )
                            # Fresh isolated context, tools=None (no recursion, no env write)
                            sub_out = call_model(model, sub_system, list(sub_messages), tools=None, **sub_kwargs)
                            if sub_out.get("tool_calls"):
                                raise RuntimeError("Recursive tool call attempted inside isolated subcall")
                            tracker.record_model_response(sub_out, is_subcall=True)
                            in_t, out_t, reas_t = _extract_tokens(sub_out)
                            rec = {
                                "parent_turn_id": turn_id,
                                "parent_tool_call_id": parent_tc_id,
                                "tool_name": tool_name,
                                "purpose": purpose,
                                "model": model,
                                "reasoning_effort": reasoning_effort,
                                "tag": sub_kwargs["tag"],
                                "input_tokens": in_t,
                                "output_tokens": out_t,
                                "reasoning_tokens": reas_t,
                                "cost_usd": float(sub_out.get("cost_usd") or 0.0),
                                "request_depth": 1,
                            }
                            subcall_records.append(rec)
                            if on_subcall_event is not None:
                                on_subcall_event(rec)
                            return sub_out

                        return _invoke_submodel

                    ctx = ToolContext(
                        seat_name=seat_name,
                        seat_role=seat_role,
                        round_no=round_no,
                        max_rounds=max_rounds,
                        model=model,
                        reasoning_effort=reasoning_effort,
                        visible_messages=public_visible,
                        turn_id=turn_id,
                        tool_call_id=tc_id,
                        invoke_submodel=_make_subcall_fn(tc_id, name),
                        request_depth=0,
                    )
                    try:
                        raw_out = reg_tool.handler(args, ctx)
                        result = _serialize_tool_output(raw_out)
                    except ToolBudgetExceededError as exc:
                        tracker.budget_rejections += 1
                        result = json.dumps(
                            {"ok": False, "tool_call_id": tc_id, "error": str(exc), "reason": "subcall_budget_exceeded"},
                            ensure_ascii=False,
                        )
                    except Exception as exc:  # noqa: BLE001
                        result = json.dumps(
                            {
                                "ok": False,
                                "tool_call_id": tc_id,
                                "error": f"{type(exc).__name__}: {exc}"[:1000],
                            },
                            ensure_ascii=False,
                        )
                else:
                    tracker.tool_calls += 1
                    result = dispatch_tool(name, args)

            event = {
                "kind": "private_chat_tool",
                "round": round_no,
                "step": loop_step,
                "tool_call_id": tc_id,
                "name": name,
                "args": args,
                "output": result,
            }
            events.append(event)
            if on_tool_event is not None:
                on_tool_event(event)
            results.append({"id": tc_id, "content": result})

        convo.append({"role": "tool_results", "results": results})
        loop_step += 1
