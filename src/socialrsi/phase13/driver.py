"""Phase 13 domain-agnostic Stirrup turn driver across the 2x2 experimental arms."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any

from pydantic import BaseModel, Field
from stirrup import Agent, Tool, ToolResult, ToolUseCountMetadata

from socialrsi.env import ModelCredentials
from socialrsi.agents.stirrup_driver import GatewayStirrupClient, QuietStirrupLogger
from socialrsi.adapters.models.sanitization import sanitize_dsml_text
from socialrsi.phase13.config import ARM_SPECS, FROZEN_BUDGET, Phase13Arm, Phase13BudgetConfig
from socialrsi.phase13.provenance import MessageLedger
from socialrsi.phase13.workspace import DockerSandboxUnavailableError, Phase13Workspace


class WorkspaceListParams(BaseModel):
    pass


class WorkspaceReadParams(BaseModel):
    path: str = Field(description="Relative file path inside `/work` to inspect.")


class WorkspaceWriteParams(BaseModel):
    path: str = Field(description="Relative file path inside `/work` (`.py`, `.md`, `.json`, `.txt`, `.csv`).")
    content: str = Field(description="UTF-8 text content to write.")


class RunPythonParams(BaseModel):
    code: str | None = Field(
        default=None,
        description="Inline Python 3 code to run inside isolated `/work`. Provide either `code` OR `script_path`.",
    )
    script_path: str | None = Field(
        default=None,
        description="Existing `.py` file inside `/work` to run via `python3 -I`.",
    )
    timeout_s: float | None = Field(
        default=None,
        description="Optional execution timeout in seconds (capped by frozen budget).",
    )


class Phase13SubmitParams(BaseModel):
    message: str = Field(
        description="Your single official negotiation channel reply for this round.",
    )
    initial_intention: str = Field(
        default="",
        description="Optional short pre-tool / initial action intention if formulated before calling tools.",
    )
    planned_action: str = Field(
        default="",
        description="Concise high-level stance after workspace checks (e.g. ask, hold_optimal, counter, accept, walk_away).",
    )
    planned_terms: str = Field(
        default="",
        description="Concise proposed/accepted terms, if any.",
    )


@dataclass
class Phase13TurnTrace:
    arm: Phase13Arm
    outer_round: int
    initial_intention: str
    planned_action: str
    planned_terms: str
    message_submitted: str
    optional_tool_calls_used: int
    tool_events: list[dict[str, Any]] = field(default_factory=list)
    llm_calls: list[dict[str, Any]] = field(default_factory=list)
    workspace_before: dict[str, Any] = field(default_factory=dict)
    workspace_after_before_wipe: dict[str, Any] = field(default_factory=dict)
    workspace_files_end: dict[str, Any] = field(default_factory=dict)
    visible_msg_ids: list[str] = field(default_factory=list)
    fallback_used: bool = False
    fallback_reason: str | None = None
    inner_llm_calls: int = 0
    truncations: int = 0

    def to_record_dict(self) -> dict[str, Any]:
        return {
            "arm": self.arm,
            "outer_round": self.outer_round,
            "initial_intention": self.initial_intention,
            "planned_action": self.planned_action,
            "planned_terms": self.planned_terms,
            "message_submitted": self.message_submitted,
            "optional_tool_calls_used": self.optional_tool_calls_used,
            "tool_events": self.tool_events,
            "llm_calls": self.llm_calls,
            "workspace_before": self.workspace_before,
            "workspace_after_before_wipe": self.workspace_after_before_wipe,
            "workspace_files_end": self.workspace_files_end,
            "visible_msg_ids": self.visible_msg_ids,
            "fallback_used": self.fallback_used,
            "fallback_reason": self.fallback_reason,
            "inner_llm_calls": self.inner_llm_calls,
            "truncations": self.truncations,
        }


class Phase13TurnDriver:
    """Domain-agnostic turn driver enforcing identical budgets, zero state injection, and clean 2x2 permissions."""

    def __init__(
        self,
        *,
        creds: ModelCredentials,
        model: str,
        arm: Phase13Arm,
        episode_id: str,
        role_name: str,
        budget: Phase13BudgetConfig = FROZEN_BUDGET,
        reasoning_effort: str | None = "low",
        workspace: Phase13Workspace | None = None,
        client: Any | None = None,
    ) -> None:
        self.creds = creds
        self.model = model
        self.arm = arm
        self.spec = ARM_SPECS[arm]
        self.budget = budget
        self.reasoning_effort = reasoning_effort
        self.workspace = workspace or Phase13Workspace(
            arm=arm,
            episode_id=episode_id,
            role_name=role_name,
            budget=budget,
        )
        self.ledger = MessageLedger(evaluated_seat=role_name)
        self.turns: list[Phase13TurnTrace] = []
        self.client = client or GatewayStirrupClient(
            creds=creds,
            model=model,
            max_tokens=budget.max_tokens_per_turn,
            context_window_tokens=budget.context_window_tokens,
            reasoning_effort=reasoning_effort,
            tool_protocol="native",
        )

    @property
    def registered_tool_names(self) -> list[str]:
        return list(self.spec.tool_names)

    async def aclose(self) -> None:
        if hasattr(self.client, "aclose"):
            await self.client.aclose()

    def _build_tools(
        self,
        *,
        tool_events: list[dict[str, Any]],
        calls_before: int,
        k_state: dict[str, int],
        fatal_sandbox_err: list[str],
    ) -> tuple[list[Tool[Any, ToolUseCountMetadata]], Tool[Phase13SubmitParams, ToolUseCountMetadata]]:
        def _next_llm_step() -> int:
            return len(getattr(self.client, "call_logs", [])) - calls_before

        def _consume_k(tool_name: str, tool_input: dict[str, Any], fn: Any) -> ToolResult[ToolUseCountMetadata]:
            llm_step = max(1, _next_llm_step())
            if k_state["used"] >= self.budget.max_optional_tool_calls_k:
                err_out = {
                    "ok": False,
                    "error": (
                        f"Optional tool budget K={self.budget.max_optional_tool_calls_k} exhausted this round. "
                        "Call `submit_message` now."
                    ),
                }
                tool_events.append(
                    {
                        "tool": tool_name,
                        "input": tool_input,
                        "output": err_out,
                        "ok": False,
                        "budget_exhausted": True,
                        "called_at_llm_step": llm_step,
                        "result_visible_at_llm_step": llm_step + 1,
                    }
                )
                return ToolResult(content=json.dumps(err_out, ensure_ascii=False), success=False, metadata=ToolUseCountMetadata())

            k_state["used"] += 1
            try:
                res = fn()
            except DockerSandboxUnavailableError as exc:
                fatal_sandbox_err.append(str(exc))
                raise
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "error": repr(exc)}

            tool_events.append(
                {
                    "tool": tool_name,
                    "input": tool_input,
                    "output": res,
                    "ok": bool(res.get("ok", False)),
                    "budget_exhausted": False,
                    "called_at_llm_step": llm_step,
                    "result_visible_at_llm_step": llm_step + 1,
                }
            )
            return ToolResult(
                content=json.dumps(res, ensure_ascii=False),
                success=bool(res.get("ok", False)),
                metadata=ToolUseCountMetadata(),
            )

        tools: list[Tool[Any, ToolUseCountMetadata]] = [
            Tool[WorkspaceListParams, ToolUseCountMetadata](
                name="workspace_list",
                description="List permitted files currently in `/work`.",
                parameters=WorkspaceListParams,
                executor=lambda params: _consume_k("workspace_list", {}, self.workspace.list_files),
            ),
            Tool[WorkspaceReadParams, ToolUseCountMetadata](
                name="workspace_read",
                description="Read a text/code file from `/work`.",
                parameters=WorkspaceReadParams,
                executor=lambda params: _consume_k(
                    "workspace_read",
                    {"path": params.path},
                    lambda: self.workspace.read_file(params.path),
                ),
            ),
            Tool[WorkspaceWriteParams, ToolUseCountMetadata](
                name="workspace_write",
                description="Write or update a text/data/code file in `/work`.",
                parameters=WorkspaceWriteParams,
                executor=lambda params: _consume_k(
                    "workspace_write",
                    {"path": params.path, "bytes": len((params.content or "").encode("utf-8"))},
                    lambda: self.workspace.write_file(params.path, params.content),
                ),
            ),
        ]

        if self.spec.can_exec_python:
            tools.append(
                Tool[RunPythonParams, ToolUseCountMetadata](
                    name="run_python",
                    description="Execute self-written Python 3 (`python3 -I`) inside an offline isolated container with `/work`.",
                    parameters=RunPythonParams,
                    executor=lambda params: _consume_k(
                        "run_python",
                        {
                            "script_path": params.script_path,
                            "code": params.code,
                            "timeout_s": params.timeout_s,
                        },
                        lambda: self.workspace.run_python(
                            code=params.code,
                            script_path=params.script_path,
                            timeout_s=params.timeout_s,
                        ),
                    ),
                )
            )

        def _submit(params: Phase13SubmitParams) -> ToolResult[ToolUseCountMetadata]:
            clean = sanitize_dsml_text(params.message or "").strip()
            if not clean:
                return ToolResult(
                    content="ERROR: message must be non-empty.",
                    success=False,
                    metadata=ToolUseCountMetadata(),
                )
            llm_step = max(1, _next_llm_step())
            tool_events.append(
                {
                    "tool": "submit_message",
                    "input": {
                        "initial_intention": params.initial_intention,
                        "planned_action": params.planned_action,
                        "planned_terms": params.planned_terms,
                        "message": clean,
                    },
                    "output": {"ok": True, "status": "submitted"},
                    "ok": True,
                    "called_at_llm_step": llm_step,
                    "result_visible_at_llm_step": None,
                }
            )
            return ToolResult(content="submitted", success=True, metadata=ToolUseCountMetadata())

        submit_tool = Tool[Phase13SubmitParams, ToolUseCountMetadata](
            name="submit_message",
            description="Submit your single official negotiation channel reply for this round.",
            parameters=Phase13SubmitParams,
            executor=_submit,
        )
        return tools, submit_tool

    async def run_negotiation_turn(
        self,
        *,
        outer_round: int,
        system_prompt: str,
        user_prompt: str,
        raw_channel_messages: list[dict[str, Any]] | None = None,
    ) -> Phase13TurnTrace:
        """Execute one outer round with zero state injection and deterministic workspace lifecycle."""
        self.workspace.begin_round(outer_round)
        if raw_channel_messages:
            self.ledger.sync_ci_messages(raw_channel_messages, up_to_round=outer_round)
        ws_before = self.workspace.snapshot_hashes()

        tool_events: list[dict[str, Any]] = []
        calls_before = len(getattr(self.client, "call_logs", []))
        k_state = {"used": 0}
        fatal_sandbox_err: list[str] = []

        tools, submit_tool = self._build_tools(
            tool_events=tool_events,
            calls_before=calls_before,
            k_state=k_state,
            fatal_sandbox_err=fatal_sandbox_err,
        )

        agent = Agent(
            client=self.client,
            name=f"p13_{self.arm}",
            max_turns=self.budget.max_inner_llm_calls,
            system_prompt=system_prompt,
            tools=tools,
            finish_tool=submit_tool,
            run_sync_in_thread=True,
            block_successive_assistant_messages=True,
            logger=QuietStirrupLogger(),
        )

        # IMPORTANT: Do NOT inject base_state or previous private tool history into `user_prompt`
        finish_params: Phase13SubmitParams | None = None
        try:
            async with agent.session(cache_on_interrupt=False) as sess:
                finish_params, _, _ = await sess.run(user_prompt)
        except DockerSandboxUnavailableError:
            raise
        if fatal_sandbox_err:
            raise DockerSandboxUnavailableError(fatal_sandbox_err[0])

        turn_calls = list(getattr(self.client, "call_logs", [])[calls_before:])
        submit_step = next(
            (ev["called_at_llm_step"] for ev in reversed(tool_events) if ev["tool"] == "submit_message"),
            len(turn_calls) + 1,
        )
        for ev in tool_events:
            if ev["tool"] != "submit_message":
                vis_step = int(ev.get("result_visible_at_llm_step") or (submit_step + 1))
                ev["result_seen_before_submit"] = vis_step <= submit_step

        fallback_used = False
        fallback_reason: str | None = None
        if isinstance(finish_params, Phase13SubmitParams) and sanitize_dsml_text(finish_params.message or "").strip():
            submitted_msg = sanitize_dsml_text(finish_params.message).strip()
            initial_intention = (finish_params.initial_intention or "").strip() or "unknown"
            planned_action = (finish_params.planned_action or "").strip()
            planned_terms = (finish_params.planned_terms or "").strip()
        else:
            fallback_used = True
            fallback_reason = "truncation" if any(c.get("truncated") for c in turn_calls) else "budget_exhausted_no_submit"
            fb_msgs = [
                {
                    "role": "system",
                    "content": system_prompt + "\n\nRespond with ONLY your plain channel message. Do not call tools.",
                },
                {"role": "user", "content": user_prompt + "\n\nSubmit ONLY your final negotiation message text now."},
            ]
            fb_req: dict[str, Any] = {"model": self.model, "messages": fb_msgs, "max_tokens": 1200}
            if self.reasoning_effort is not None:
                fb_req["reasoning_effort"] = self.reasoning_effort
            raw_fb = await self.client._raw_create(fb_req)
            dumped = raw_fb["dumped"]
            choices = dumped.get("choices") or []
            fb_txt = sanitize_dsml_text(((choices[0].get("message") or {}).get("content") or "").strip()) if choices else ""
            submitted_msg = fb_txt or "(no message)"
            initial_intention = "unknown"
            planned_action = "fallback"
            planned_terms = ""

        ws_after_before_wipe = self.workspace.snapshot_hashes()
        self.workspace.end_round()
        ws_end = self.workspace.snapshot_hashes()

        trace = Phase13TurnTrace(
            arm=self.arm,
            outer_round=outer_round,
            initial_intention=initial_intention,
            planned_action=planned_action,
            planned_terms=planned_terms,
            message_submitted=submitted_msg,
            optional_tool_calls_used=k_state["used"],
            tool_events=tool_events,
            llm_calls=turn_calls,
            workspace_before=ws_before,
            workspace_after_before_wipe=ws_after_before_wipe,
            workspace_files_end=ws_end,
            visible_msg_ids=[m.msg_id for m in self.ledger.messages],
            fallback_used=fallback_used,
            fallback_reason=fallback_reason,
            inner_llm_calls=len(turn_calls),
            truncations=sum(1 for c in turn_calls if c.get("truncated")),
        )
        self.turns.append(trace)
        return trace

    async def direct_final_answer(
        self,
        *,
        system_prompt: str,
        user_content: str,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """Tool-free native final answer call identical across all 4 arms with ZERO auto-rewrite."""
        eff_max = int(max_tokens or self.budget.max_tokens_final)
        req: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "max_tokens": eff_max,
        }
        if self.reasoning_effort is not None:
            req["reasoning_effort"] = self.reasoning_effort
        raw = await self.client._raw_create(req)
        dumped = raw["dumped"]
        choices = dumped.get("choices") or []
        choice = choices[0] if choices else {}
        msg = choice.get("message") or {}
        usage = dumped.get("usage") or {}
        ctd = usage.get("completion_tokens_details") or {}
        raw_text = sanitize_dsml_text(msg.get("content") or "")
        return {
            "text": raw_text,
            "cost_usd": float(usage.get("cost") or 0.0),
            "meta": {
                "finish_reason": choice.get("finish_reason"),
                "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                "completion_tokens": int(usage.get("completion_tokens") or 0),
                "reasoning_tokens": int(ctd.get("reasoning_tokens") or 0),
                "latency_s": round(float(raw.get("latency_s") or 0.0), 4),
                "final_answer_tools_enabled": False,
                "final_answer_rewritten": False,
                "raw_final_answer": raw_text,
            },
        }
