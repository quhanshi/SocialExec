"""Shared execution helpers, parsers, and registry for scenario-agnostic TurnMethods."""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field
import json
import re
from typing import Any, Callable, Sequence
import uuid

from socialrsi.agents.registry import ToolBudgetExceededError
from socialrsi.agents.tool_loop import (
    DEFAULT_CLOSING_PROMPT,
    TurnBudgetTracker,
    _append_user_instruction,
    _make_turn_helpers,
)
from socialrsi.core.models import Action
from socialrsi.core.turn_protocol import (
    ActionReceipt,
    ActionSpec,
    ScenarioTurnAdapter,
    TurnDecision,
    TurnMethod,
    TurnObservation,
    TurnRuntimeServices,
)

EXTERNAL_METHOD_ARMS = ("self_refine", "codeact", "voi_text", "voi_exec")

_PY_BLOCK_RE = re.compile(r"```(?:python|py)\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
_EXECUTE_TAG_RE = re.compile(r"<execute>(.*?)</execute>", re.DOTALL | re.IGNORECASE)
_GENERIC_BLOCK_RE = re.compile(r"```\s*\n(.*?)```", re.DOTALL)


def emit_activity(services: TurnRuntimeServices, kind: str):
    if services.on_activity is not None:
        return services.on_activity(kind)
    return nullcontext()


def emit_event(services: TurnRuntimeServices, event: dict[str, Any]) -> None:
    if services.on_event is not None:
        services.on_event(event)


def extract_json_object(text: str) -> dict[str, Any] | None:
    """Best-effort extraction of a JSON object from plain text or fenced markdown."""
    raw = str(text or "").strip()
    if not raw:
        return None
    fenced = re.search(r"```(?:json)?\s*\n(.*?)```", raw, re.DOTALL | re.IGNORECASE)
    candidates = [fenced.group(1).strip()] if fenced else []
    candidates.append(raw)
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        candidates.append(raw[start : end + 1])
    for cand in candidates:
        try:
            parsed = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def extract_python_code(text: str) -> str | None:
    """Extract a Python code block from fenced markdown or <execute> tags."""
    raw = str(text or "")
    matches = _PY_BLOCK_RE.findall(raw)
    if matches:
        code = "\n\n".join(m.strip() for m in matches if m.strip()).strip()
        return code or None
    tag_matches = _EXECUTE_TAG_RE.findall(raw)
    if tag_matches:
        code = "\n\n".join(m.strip() for m in tag_matches if m.strip()).strip()
        return code or None
    gen = _GENERIC_BLOCK_RE.findall(raw)
    if gen:
        code = "\n\n".join(m.strip() for m in gen if m.strip()).strip()
        if code:
            return code
    return None


def find_primary_message_action(specs: Sequence[ActionSpec]) -> ActionSpec | None:
    """Select the canonical turn-posting action (post_message / send_message / first ends_turn non-terminal)."""
    by_name = {s.name: s for s in specs}
    for preferred in ("post_message", "send_message"):
        if preferred in by_name:
            return by_name[preferred]
    for spec in specs:
        if spec.ends_turn and not spec.ends_episode:
            return spec
    return specs[0] if specs else None


def has_working_tools(specs: Sequence[ActionSpec]) -> bool:
    """Return True when the scenario exposes non-turn-ending workspace/environment actions."""
    return any(not spec.ends_turn for spec in specs)


def uses_tool_mode(specs: Sequence[ActionSpec]) -> bool:
    """Return True when the scenario requires structured tool calls (working tools or multiple actions)."""
    return has_working_tools(specs) or len(specs) > 1


def build_message_payload(spec: ActionSpec, text: str) -> dict[str, Any]:
    """Construct arguments for a message/closing ActionSpec from plain text."""
    props = (spec.input_schema or {}).get("properties") or {}
    required = list((spec.input_schema or {}).get("required") or [])
    for key in ("text", "message", "note", "content"):
        if key in props or key in required:
            return {key: text}
    if required:
        return {required[0]: text}
    if props:
        first = next(iter(props))
        return {first: text}
    return {"text": text}


def action_specs_to_tool_defs(specs: Sequence[ActionSpec]) -> list[dict[str, Any]]:
    return [
        {
            "name": s.name,
            "description": s.description,
            "input_schema": dict(s.input_schema),
        }
        for s in specs
    ]


def format_action_specs_for_python(specs: Sequence[ActionSpec]) -> str:
    """Format ActionSpecs as pre-imported Python function signatures for CodeAct."""
    lines = []
    for spec in specs:
        schema = spec.input_schema or {}
        props = schema.get("properties") or {}
        required = set(schema.get("required") or ())
        sig_parts = []
        for pname, pinfo in props.items():
            ptype = pinfo.get("type", "any") if isinstance(pinfo, dict) else "any"
            if pname in required:
                sig_parts.append(f"{pname}: {ptype}")
            else:
                sig_parts.append(f"{pname}: {ptype} = None")
        flags = []
        if spec.ends_turn:
            flags.append("ends turn")
        if spec.ends_episode:
            flags.append("ends episode")
        suffix = f" [{' & '.join(flags)}]" if flags else ""
        lines.append(f"- `{spec.name}({', '.join(sig_parts)})`{suffix}: {spec.description}")
    return "\n".join(lines)


def format_visible_history(visible_messages: Sequence[dict[str, Any]]) -> str:
    if not visible_messages:
        return "(no prior public channel messages)"
    lines = []
    for idx, msg in enumerate(visible_messages, start=1):
        rnd = msg.get("round", 1)
        seat = msg.get("seat", "unknown")
        text = str(msg.get("text") or "").strip()
        lines.append(f"[{idx} | R{rnd} | {seat}] {text}")
    return "\n".join(lines)


@dataclass
class TurnExecutionContext:
    """Unified per-turn budget, model invocation, and receipt collector for TurnMethods."""

    obs: TurnObservation
    services: TurnRuntimeServices
    closing_prompt: str = DEFAULT_CLOSING_PROMPT
    turn_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    tracker: TurnBudgetTracker = field(init=False)
    call_records: list[dict[str, Any]] = field(default_factory=list)
    receipts: list[ActionReceipt] = field(default_factory=list)
    trace: list[dict[str, Any]] = field(default_factory=list)
    posts: list[str] = field(default_factory=list)
    ended_episode: bool = False
    end_reason: str | None = None
    turn_closed: bool = False
    python_exec_calls: int = 0
    _specs_by_name: dict[str, ActionSpec] = field(init=False, default_factory=dict)

    def __post_init__(self) -> None:
        self._specs_by_name = {s.name: s for s in self.obs.action_specs}
        self.tracker = TurnBudgetTracker(policy=self.services.budget_policy)
        (
            self._strict,
            self._token_limit,
            self._fallback_history,
            self.closing_reserve,
            self._request_options,
            self._invoke,
        ) = _make_turn_helpers(
            call_model=self.services.call_model,
            model=self.services.model,
            system=self.obs.system_prompt,
            messages=self.obs.messages,
            closing_prompt=self.closing_prompt,
            policy=self.services.budget_policy,
            tracker=self.tracker,
            extra=dict(self.services.call_kwargs),
            call_records=self.call_records,
        )

    @property
    def max_steps_display(self) -> int:
        return self.services.budget_policy.max_private_steps_per_turn + 1

    def report_step(self, step_idx: int) -> None:
        if self.services.on_step is not None:
            self.services.on_step(step_idx, self.max_steps_display)

    def can_continue_private(self) -> bool:
        return self.tracker.can_continue_private_turn()

    def can_invoke_subcall(self) -> bool:
        return self.tracker.check_subcall_budget() is None

    def call_main(
        self,
        *,
        system: str,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[dict[str, Any]] | None = None,
        stage: str,
        reserve_closing: bool = True,
        requested_max_tokens: int | None = None,
        count_private_step: bool = True,
    ) -> dict[str, Any]:
        reserve = self.closing_reserve if reserve_closing else 0
        opts, reserved = self._request_options(
            system,
            messages,
            tools,
            reserve=reserve,
            requested=requested_max_tokens,
        )
        base_tag = str(opts.get("tag") or f"{self.obs.seat_name}/r{self.obs.round_no}")
        opts["tag"] = f"{base_tag}/{stage}"
        out = self._invoke(system, messages, tools, opts, reserved, child=False, stage=stage)
        if count_private_step:
            self.tracker.private_steps += 1
        return out

    def call_submodel(
        self,
        *,
        sub_system: str,
        sub_messages: Sequence[dict[str, Any]],
        stage: str,
        requested_max_tokens: int | None = None,
    ) -> dict[str, Any]:
        reason = self.tracker.check_subcall_budget()
        if reason is not None:
            self.tracker.budget_rejections += 1
            raise ToolBudgetExceededError(reason)
        opts, reserved = self._request_options(
            sub_system,
            sub_messages,
            None,
            reserve=self.closing_reserve,
            requested=requested_max_tokens,
        )
        base_tag = str(opts.get("tag") or f"{self.obs.seat_name}/r{self.obs.round_no}")
        opts["tag"] = f"{base_tag}/{stage}"
        return self._invoke(sub_system, sub_messages, None, opts, reserved, child=True, stage=stage)

    def call_closing(
        self,
        *,
        system: str | None = None,
        messages: Sequence[dict[str, Any]] | None = None,
        stage: str = "public_closing",
    ) -> dict[str, Any]:
        sys_prompt = system if system is not None else self.obs.system_prompt
        convo = list(messages if messages is not None else _append_user_instruction(self.obs.messages, self.closing_prompt))
        try:
            opts, reserved = self._request_options(sys_prompt, convo, None)
        except ToolBudgetExceededError:
            convo = list(self._fallback_history)
            sys_prompt = self.obs.system_prompt
            opts, reserved = self._request_options(sys_prompt, convo, None)
        base_tag = str(opts.get("tag") or f"{self.obs.seat_name}/r{self.obs.round_no}")
        opts["tag"] = f"{base_tag}/{stage}"
        return self._invoke(sys_prompt, convo, None, opts, reserved, child=False, stage=stage)

    def check_action_budget(self, name: str) -> str | None:
        """Check strict tool/turn-closure budget BEFORE executing an environment action."""
        if self.turn_closed or self.ended_episode:
            return "turn_already_closed"
        policy = self.services.budget_policy
        if not policy.is_strict or policy.max_tool_calls_per_turn is None:
            return None
        spec = self._specs_by_name.get(name)
        is_turn_ending = bool(spec is not None and spec.ends_turn)
        reserve = 1 if (policy.reserve_public_closing and not is_turn_ending) else 0
        if self.tracker.tool_calls + 1 + reserve > policy.max_tool_calls_per_turn:
            return "tool_call_budget_exceeded"
        return None

    def record_receipt(self, receipt: ActionReceipt) -> None:
        self.tracker.tool_calls += 1
        self.receipts.append(receipt)
        if receipt.action.kind in ("message", "submit") or receipt.ended_turn:
            post_txt = str(receipt.metadata.get("post_text") or "").strip()
            if post_txt:
                self.posts.append(post_txt)
        if receipt.ended_turn:
            self.turn_closed = True
        if receipt.ended_episode:
            self.ended_episode = True
            self.end_reason = str(receipt.metadata.get("end_reason") or receipt.action.name)

    def execute_adapter_action(
        self,
        adapter: ScenarioTurnAdapter,
        name: str,
        arguments: dict[str, Any],
    ) -> ActionReceipt:
        reason = self.check_action_budget(name)
        if reason is not None:
            self.tracker.budget_rejections += 1
            blocked_act = Action(
                kind="budget_blocked",
                seat=self.obs.seat_name,
                name=name,
                payload=dict(arguments or {}),
                round_no=self.obs.round_no,
                step=len(self.receipts),
            )
            msg = (
                "ERROR: Turn already ended; no further environment actions allowed."
                if reason == "turn_already_closed"
                else "ERROR: tool_call_budget_exceeded; finalize your turn now."
            )
            emit_event(
                self.services,
                {
                    "kind": "method_action_blocked",
                    "round": self.obs.round_no,
                    "name": name,
                    "reason": reason,
                },
            )
            return ActionReceipt(action=blocked_act, ok=False, output=msg, metadata={"reason": reason})

        with emit_activity(self.services, name):
            receipt = adapter.execute_action(name, arguments)
        self.record_receipt(receipt)
        emit_event(
            self.services,
            {
                "kind": "method_action",
                "round": self.obs.round_no,
                "name": name,
                "args": arguments,
                "ok": receipt.ok,
                "ended_turn": receipt.ended_turn,
                "ended_episode": receipt.ended_episode,
                "output": receipt.output[:1000],
            },
        )
        return receipt

    def commit_text_action(
        self,
        adapter: ScenarioTurnAdapter,
        text: str,
    ) -> ActionReceipt | None:
        spec = find_primary_message_action(self.obs.action_specs)
        if spec is None:
            clean = str(text or "").strip()
            if clean:
                self.posts.append(clean)
            return None
        payload = build_message_payload(spec, text)
        return self.execute_adapter_action(adapter, spec.name, payload)

    def build_decision(
        self,
        *,
        method_name: str,
        final_text: str,
        steps_taken: int,
    ) -> TurnDecision:
        clean_posts = tuple(p for p in self.posts if p)
        resolved_text = clean_posts[0] if clean_posts else (str(final_text or "").strip() or "(no message)")
        return TurnDecision(
            final_text=resolved_text,
            posts=clean_posts or ((resolved_text,) if resolved_text else ()),
            ended_episode=self.ended_episode,
            end_reason=self.end_reason,
            action_receipts=tuple(self.receipts),
            method_name=method_name,
            method_trace=list(self.trace),
            call_records=list(self.call_records),
            budget={**self.tracker.to_dict(), "python_exec_calls": self.python_exec_calls},
            total_cost_usd=self.tracker.cost_usd,
            steps_taken=steps_taken,
            step_limit_fallback=self.tracker.step_limit_fallback,
            turn_id=self.turn_id,
        )


def create_method(arm: str, **kwargs: Any) -> TurnMethod:
    """Instantiate one of the Chapter 5 external baseline methods by arm name."""
    from socialrsi.agents.methods.codeact import CodeActMethod
    from socialrsi.agents.methods.self_refine import SelfRefineMethod
    from socialrsi.agents.methods.voi import VoIMethod

    if arm == "self_refine":
        return SelfRefineMethod(**kwargs)
    if arm == "codeact":
        return CodeActMethod(**kwargs)
    if arm == "voi_text":
        return VoIMethod(backend="text", **kwargs)
    if arm == "voi_exec":
        return VoIMethod(backend="exec", **kwargs)
    raise ValueError(f"Unsupported external TurnMethod arm: {arm!r}")


__all__ = [
    "EXTERNAL_METHOD_ARMS",
    "TurnExecutionContext",
    "action_specs_to_tool_defs",
    "build_message_payload",
    "create_method",
    "emit_activity",
    "emit_event",
    "extract_json_object",
    "extract_python_code",
    "find_primary_message_action",
    "format_action_specs_for_python",
    "format_visible_history",
    "has_working_tools",
    "uses_tool_mode",
]
