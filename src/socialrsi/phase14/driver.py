"""Phase 14 turn driver and causal step telemetry."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import threading
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from stirrup import Agent, Tool, ToolResult, ToolUseCountMetadata
from stirrup.clients.utils import to_openai_tools

from socialrsi.env import ModelCredentials
from socialrsi.phase3.stirrup_agent import GatewayStirrupClient, QuietStirrupLogger
from socialrsi.phase9.llm_client import sanitize_dsml_text
from socialrsi.phase13.config import Phase13BudgetConfig
from socialrsi.phase13.workspace import (
    DockerPythonExecutor,
    DockerSandboxUnavailableError,
    Phase13Workspace,
)
from socialrsi.phase14.config import ARM_SPECS, FROZEN_BUDGET, Phase14Arm, Phase14ArmSpec, Phase14BudgetConfig
from socialrsi.phase14.constraint_solver import ConstraintSolver
from socialrsi.phase14.counterfactual_sim import CounterfactualSimulator
from socialrsi.phase14.draft_checker import DraftConsistencyChecker
from socialrsi.phase14.scheduler import FatalQuotaOrAuthError, RateLimitSignal
from socialrsi.phase14.state_ledger import StateLedger


class _SemaphoreDockerExecutor:
    """Thin wrapper enforcing shared docker_semaphore concurrency bounds without changing Docker executor behavior."""

    def __init__(self, inner: DockerPythonExecutor, semaphore: threading.Semaphore | None = None) -> None:
        self.inner = inner
        self.semaphore = semaphore

    def execute(self, **kwargs: Any) -> dict[str, Any]:
        if self.semaphore is None:
            return self.inner.execute(**kwargs)
        with self.semaphore:
            return self.inner.execute(**kwargs)


# --- Tool parameter schemas (flat & low-reasoning-friendly) ---

class WorkspaceListParams(BaseModel):
    pass


class WorkspaceReadParams(BaseModel):
    path: str = Field(description="Relative file path inside `/work` to inspect.")


class WorkspaceWriteParams(BaseModel):
    path: str = Field(description="Relative file path inside `/work` (`.py`, `.md`, `.json`, `.txt`, `.csv`).")
    content: str = Field(description="UTF-8 text content to write.")


class RunPythonParams(BaseModel):
    code: str | None = Field(default=None, description="Inline Python 3 code to run in isolated `/work`.")
    script_path: str | None = Field(default=None, description="Existing `.py` file inside `/work` to execute.")
    timeout_s: float | None = Field(default=None, description="Optional timeout (capped by frozen budget).")


class StateUpdateParams(BaseModel):
    updates: list[dict[str, Any]] = Field(
        description=(
            "List of state updates: {op:'add'|'confirm'|'modify'|'withdraw'|'supersede'|'expire', "
            "kind:'fact'|'offer'|'commitment'|'constraint'|'assumption'|'open_question', "
            "actor, subject, key, value, source_msg_id, origin_source_id?, entry_id?, valid_until_round?, notes?}. "
            "Ex: [{'op':'add','kind':'offer','actor':'Partner','subject':'shift','key':'slot','value':'AM','source_msg_id':'M0001'}]"
        )
    )


class StateQueryParams(BaseModel):
    kind: str | None = Field(default=None, description="Filter by kind: fact/offer/commitment/constraint/assumption/open_question.")
    actor: str | None = Field(default=None, description="Filter by actor name.")
    subject: str | None = Field(default=None, description="Filter by subject.")
    status: str | None = Field(default=None, description="Filter by status: active/confirmed/modified/withdrawn/superseded/expired.")
    since_round: int | None = Field(default=None, description="Filter entries updated at or after this round.")


class SolveOptionsParams(BaseModel):
    mode: str = Field(description="One of: `options`, `integer_split`, `schedule`.")
    params: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Ex integer_split: {'items':{'A':3,'B':3},'self_values':{'A':5,'B':1},'partner_values':{'A':1,'B':5}}; "
            "options: {'issues':{'slot':{'AM':[10,8],'PM':[4,12]}}}; "
            "schedule: {'start_place':'Hub','start_time':'09:00','travel_minutes':{...},'tasks':[{'name':'T1','place':'P','window':['09:00','10:00'],'duration_min':20}]}. "
            "Partial patches reuse cached inputs."
        ),
    )
    scenarios: list[dict[str, Any]] | None = Field(default=None, description="Optional list of {name, patch} competing assumption scenarios.")
    candidate_plans: list[Any] | None = Field(default=None, description="Optional specific candidates to verify and compare.")
    objective: str = Field(default="max_joint", description="`max_joint`, `max_self`, `max_other`, or `schedule_best`.")
    reuse_cached: bool = Field(default=True, description="Reuse previously validated inputs from earlier rounds.")


class SimulateBranchesParams(BaseModel):
    actions: list[dict[str, Any]] = Field(
        description="Candidate own actions: [{name, kind:'accept'|'counter'|'ask_and_wait'|'disclose_info'|'withdraw'|'walk_away', payoff?, standing_payoff?, walkaway_payoff?}]."
    )
    hypotheses: list[dict[str, Any]] | None = Field(
        default=None,
        description="Optional hypothesis upserts/revokes: [{op?:'upsert'|'update'|'revoke', hypothesis_id, description?, partner_reaction?, support_source_ids?, refute_source_ids?, standing_offer_kept?, reaction_payoff?, prob_range?}].",
    )


class CheckDraftParams(BaseModel):
    draft_message: str = Field(description="Exact candidate outgoing channel message to inspect before `submit_message`.")
    planned_action: str = Field(default="", description="Concise intended action (e.g. hold, counter, accept, ask, refocus).")
    planned_terms: str = Field(default="", description="Concise intended terms, if any.")
    public_totals: dict[str, int] | None = Field(default=None, description="Optional item conservation totals {item: total}.")
    required_tags: list[str] | None = Field(default=None, description="Optional explicit required format tags from public rules.")
    referenced_entry_ids: list[str] | None = Field(default=None, description="Optional ledger entry IDs referenced by draft.")


class Phase14SubmitParams(BaseModel):
    message: str = Field(description="Single official channel reply for this round.")
    initial_intention: str = Field(default="", description="Optional initial intention formulated BEFORE calling tools.")
    planned_action: str = Field(default="", description="High-level stance for this submission.")
    planned_terms: str = Field(default="", description="Concise terms if proposing/accepting.")
    cited_auto_summary_ids: list[str] = Field(
        default_factory=list,
        description="Optional message/entry IDs from `[AUTO STATE DELTA]` you relied on.",
    )


@dataclass
class Phase14TurnTrace:
    arm: Phase14Arm
    outer_round: int
    initial_intention: str
    planned_action: str
    planned_terms: str
    message_submitted: str
    cited_auto_summary_ids: list[str]
    optional_tool_calls_used: int
    auto_delta_text: str | None = None
    auto_delta_meta: dict[str, Any] | None = None
    tool_events: list[dict[str, Any]] = field(default_factory=list)
    llm_calls: list[dict[str, Any]] = field(default_factory=list)
    workspace_files_end: dict[str, Any] = field(default_factory=dict)
    fallback_used: bool = False
    fallback_reason: str | None = None
    inner_llm_calls: int = 0
    text_control: bool = False
    truncations: int = 0
    workspace_prompt_suffix: str | None = None

    @property
    def text_review_calls(self) -> int:
        return sum(call.get("stage") == "text_review" for call in self.llm_calls)

    @property
    def text_review_prompt_tokens(self) -> int:
        return self._text_review_tokens("prompt_tokens")

    @property
    def text_review_completion_tokens(self) -> int:
        return self._text_review_tokens("completion_tokens")

    @property
    def text_review_reasoning_tokens(self) -> int:
        return self._text_review_tokens("reasoning_tokens")

    def _text_review_tokens(self, token_field: str) -> int:
        return sum(int(call[token_field]) for call in self.llm_calls if call.get("stage") == "text_review")

    def to_record_dict(self) -> dict[str, Any]:
        record = {
            "arm": self.arm,
            "outer_round": self.outer_round,
            "initial_intention": self.initial_intention,
            "planned_action": self.planned_action,
            "planned_terms": self.planned_terms,
            "message_submitted": self.message_submitted,
            "cited_auto_summary_ids": self.cited_auto_summary_ids,
            "optional_tool_calls_used": self.optional_tool_calls_used,
            "auto_delta_meta": self.auto_delta_meta,
            "auto_delta_text": self.auto_delta_text,
            "tool_events": self.tool_events,
            "llm_calls": self.llm_calls,
            "workspace_files_end": self.workspace_files_end,
            "fallback_used": self.fallback_used,
            "fallback_reason": self.fallback_reason,
            "inner_llm_calls": self.inner_llm_calls,
            "truncations": self.truncations,
        }
        if self.workspace_prompt_suffix is not None:
            record["workspace_prompt_suffix"] = self.workspace_prompt_suffix
        if self.text_control:
            record.update(
                text_review_calls=self.text_review_calls,
                text_review_prompt_tokens=self.text_review_prompt_tokens,
                text_review_completion_tokens=self.text_review_completion_tokens,
                text_review_reasoning_tokens=self.text_review_reasoning_tokens,
            )
        return record


class Phase14TurnDriver:
    """Evaluated turn driver with native submission and the frozen budgets."""

    def __init__(
        self,
        *,
        creds: ModelCredentials,
        model: str,
        arm: Phase14Arm,
        episode_id: str,
        role_name: str,
        all_seats: list[str] | None = None,
        budget: Phase14BudgetConfig = FROZEN_BUDGET,
        reasoning_effort: str | None = "low",
        docker_semaphore: threading.Semaphore | None = None,
        client: Any | None = None,
        ledger: StateLedger | None = None,
        spec_override: Phase14ArmSpec | None = None,
        text_control: bool = False,
        meter_gateway_attempts: bool = False,
    ) -> None:
        self.creds = creds
        self.model = model
        self.arm = arm
        self.spec = spec_override or ARM_SPECS[arm]
        self.text_control = text_control
        self.budget = budget
        self.reasoning_effort = reasoning_effort

        p13_budget = Phase13BudgetConfig(
            default_model=budget.default_model,
            default_reasoning_effort=budget.default_reasoning_effort,
            max_inner_llm_calls=budget.max_inner_llm_calls_per_turn,
            max_optional_tool_calls_k=budget.max_optional_tool_calls_k_per_turn,
            max_tokens_per_turn=budget.max_tokens_per_call,
            max_tokens_final=budget.max_tokens_final,
            context_window_tokens=budget.context_window_tokens,
            max_tool_output_chars=budget.max_tool_output_chars,
            max_file_bytes=budget.max_file_bytes,
            max_workspace_files=budget.max_workspace_files,
            max_workspace_total_bytes=budget.max_workspace_total_bytes,
            python_timeout_s=budget.python_timeout_s,
            docker_image=budget.docker_image,
            allowed_extensions=budget.allowed_extensions,
        )
        ws_arm = "D_exec_persist" if self.spec.can_exec_python else "B_notes"
        executor = (
            _SemaphoreDockerExecutor(DockerPythonExecutor(p13_budget), docker_semaphore)
            if self.spec.can_exec_python
            else None
        )
        self.workspace = Phase13Workspace(
            arm=ws_arm,
            episode_id=episode_id,
            role_name=role_name,
            budget=p13_budget,
            executor=executor,
        )
        self.ledger = ledger or StateLedger(evaluated_seat=role_name, all_seats=all_seats)
        self.solver = ConstraintSolver(evaluated_seat=role_name)
        self.simulator = CounterfactualSimulator()
        self.draft_checker = DraftConsistencyChecker()
        self.turns: list[Phase14TurnTrace] = []

        self.client = client or GatewayStirrupClient(
            creds=creds,
            model=model,
            max_tokens=budget.max_tokens_per_call,
            context_window_tokens=budget.context_window_tokens,
            reasoning_effort=reasoning_effort,
            tool_protocol="native",
            max_retries=0 if meter_gateway_attempts else 4,
            raise_on_error=True,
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
    ) -> tuple[list[Tool[Any, ToolUseCountMetadata]], Tool[Phase14SubmitParams, ToolUseCountMetadata]]:
        def _next_llm_step() -> int:
            return len(getattr(self.client, "call_logs", [])) - calls_before

        def _run_tool(tool_name: str, tool_input: dict[str, Any], fn: Any) -> ToolResult[ToolUseCountMetadata]:
            llm_step = max(1, _next_llm_step())
            if k_state["used"] >= self.budget.max_optional_tool_calls_k_per_turn:
                err = {
                    "ok": False,
                    "error": (
                        f"Optional tool budget K={self.budget.max_optional_tool_calls_k_per_turn} reached this round. "
                        "Call `submit_message` now."
                    ),
                }
                tool_events.append(
                    {
                        "tool": tool_name,
                        "input": tool_input,
                        "output": err,
                        "ok": False,
                        "budget_exhausted": True,
                        "called_at_llm_step": llm_step,
                        "result_visible_at_llm_step": llm_step + 1,
                    }
                )
                return ToolResult(content=json.dumps(err, ensure_ascii=False), success=False, metadata=ToolUseCountMetadata())

            k_state["used"] += 1
            try:
                res = fn()
            except DockerSandboxUnavailableError as exc:
                fatal_sandbox_err.append(str(exc))
                raise
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "error": repr(exc)}

            content_str = json.dumps(res, ensure_ascii=False)
            if len(content_str) > self.budget.max_tool_output_chars:
                content_str = content_str[: self.budget.max_tool_output_chars - 20] + '..."[truncated]"}'
            tool_events.append(
                {
                    "tool": tool_name,
                    "input": tool_input,
                    "output": res,
                    "ok": bool(res.get("ok", True)),
                    "budget_exhausted": False,
                    "called_at_llm_step": llm_step,
                    "result_visible_at_llm_step": llm_step + 1,
                }
            )
            return ToolResult(content=content_str, success=bool(res.get("ok", True)), metadata=ToolUseCountMetadata())

        tools: list[Tool[Any, ToolUseCountMetadata]] = [
            Tool[WorkspaceListParams, ToolUseCountMetadata](
                name="workspace_list",
                description="List persistent workspace files in `/work`.",
                parameters=WorkspaceListParams,
                executor=lambda params: _run_tool("workspace_list", {}, self.workspace.list_files),
            ),
            Tool[WorkspaceReadParams, ToolUseCountMetadata](
                name="workspace_read",
                description="Read a saved text/code file from `/work`.",
                parameters=WorkspaceReadParams,
                executor=lambda params: _run_tool("workspace_read", {"path": params.path}, lambda: self.workspace.read_file(params.path)),
            ),
            Tool[WorkspaceWriteParams, ToolUseCountMetadata](
                name="workspace_write",
                description="Save/update a persistent file in `/work` (`.py`, `.md`, `.json`, `.txt`, `.csv`).",
                parameters=WorkspaceWriteParams,
                executor=lambda params: _run_tool(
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
                    description="Run self-written Python 3 (`python3 -I`) inside an offline isolated container with `/work`.",
                    parameters=RunPythonParams,
                    executor=lambda params: _run_tool(
                        "run_python",
                        {"script_path": params.script_path, "code": params.code, "timeout_s": params.timeout_s},
                        lambda: self.workspace.run_python(code=params.code, script_path=params.script_path, timeout_s=params.timeout_s),
                    ),
                )
            )

        if self.spec.has_prebuilt_tools:
            tools.extend(
                [
                    Tool[StateUpdateParams, ToolUseCountMetadata](
                        name="state_update",
                        description=(
                            "Batch-update visible facts, offers, commitments, constraints, or assumptions with message provenance. "
                            "Ex: updates=[{'op':'add','kind':'offer','actor':'Partner','subject':'shift','key':'slot','value':'AM','source_msg_id':'M0001'}]."
                        ),
                        parameters=StateUpdateParams,
                        executor=lambda params: _run_tool(
                            "state_update",
                            {"updates": params.updates},
                            lambda: self.ledger.batch_update(params.updates),
                        ),
                    ),
                    Tool[StateQueryParams, ToolUseCountMetadata](
                        name="state_query",
                        description=(
                            "Query active entries, superseded/withdrawn items, conflicts, open questions, and remaining reply turns. "
                            "Ex: kind='offer', status='active'."
                        ),
                        parameters=StateQueryParams,
                        executor=lambda params: _run_tool(
                            "state_query",
                            params.model_dump(),
                            lambda: self.ledger.query(
                                kind=params.kind,
                                actor=params.actor,
                                subject=params.subject,
                                status=params.status,
                                since_round=params.since_round,
                            ),
                        ),
                    ),
                    Tool[SolveOptionsParams, ToolUseCountMetadata](
                        name="solve_options",
                        description=(
                            "Solve options, integer_split, or time-window schedule constraints and compare candidates across assumptions (unknowns kept unknown). "
                            "Ex: mode='schedule', params={'start_place':'Hub','start_time':'09:00','travel_minutes':..., 'tasks':[...]}."
                        ),
                        parameters=SolveOptionsParams,
                        executor=lambda params: _run_tool(
                            "solve_options",
                            params.model_dump(),
                            lambda: self.solver.solve(
                                mode=params.mode,
                                params=params.params,
                                scenarios=params.scenarios,
                                candidate_plans=params.candidate_plans,
                                objective=params.objective,
                                reuse_cached=params.reuse_cached,
                            ),
                        ),
                    ),
                    Tool[SimulateBranchesParams, ToolUseCountMetadata](
                        name="simulate_branches",
                        description=(
                            "Fork a read-only snapshot to deterministically simulate `own_action -> partner_reaction -> next_own_choice` under competing hypotheses. "
                            "Ex: actions=[{'name':'counter','kind':'counter','payoff':42,'standing_payoff':40}]."
                        ),
                        parameters=SimulateBranchesParams,
                        executor=lambda params: _run_tool(
                            "simulate_branches",
                            params.model_dump(),
                            lambda: self.simulator.simulate_branches(
                                ledger_snapshot=self.ledger.snapshot(),
                                actions=params.actions,
                                hypotheses=params.hypotheses,
                            ),
                        ),
                    ),
                    Tool[CheckDraftParams, ToolUseCountMetadata](
                        name="check_draft",
                        description=(
                            "Non-blocking check of outgoing draft_message for stale offers, conservation errors, reply-window issues, or plan mismatch. "
                            "Ex: draft_message='...your reply...', planned_action='hold', referenced_entry_ids=['E0002']."
                        ),
                        parameters=CheckDraftParams,
                        executor=lambda params: _run_tool(
                            "check_draft",
                            params.model_dump(),
                            lambda: self.draft_checker.check_draft(
                                ledger=self.ledger,
                                draft_message=params.draft_message,
                                planned_action=params.planned_action,
                                planned_terms=params.planned_terms,
                                public_totals=params.public_totals,
                                required_tags=params.required_tags,
                                referenced_entry_ids=params.referenced_entry_ids,
                            ),
                        ),
                    ),
                ]
            )

        tools = [tool for tool in tools if tool.name in self.registered_tool_names]
        return tools, self._submit_tool(tool_events, calls_before)

    def _submit_tool(
        self, tool_events: list[dict[str, Any]], calls_before: int
    ) -> Tool[Phase14SubmitParams, ToolUseCountMetadata]:
        def _submit(params: Phase14SubmitParams) -> ToolResult[ToolUseCountMetadata]:
            clean = sanitize_dsml_text(params.message or "").strip()
            if not clean:
                return ToolResult(content="ERROR: message must be non-empty.", success=False, metadata=ToolUseCountMetadata())
            llm_step = max(1, len(getattr(self.client, "call_logs", [])) - calls_before)
            tool_events.append(
                {
                    "tool": "submit_message",
                    "input": {
                        "initial_intention": params.initial_intention,
                        "planned_action": params.planned_action,
                        "planned_terms": params.planned_terms,
                        "cited_auto_summary_ids": params.cited_auto_summary_ids,
                        "message": clean,
                    },
                    "output": {"ok": True, "status": "submitted"},
                    "ok": True,
                    "called_at_llm_step": llm_step,
                    "result_visible_at_llm_step": None,
                }
            )
            return ToolResult(content="submitted", success=True, metadata=ToolUseCountMetadata())

        return Tool[Phase14SubmitParams, ToolUseCountMetadata](
            name="submit_message",
            description="Submit your single official message for this round.",
            parameters=Phase14SubmitParams,
            executor=_submit,
        )

    def _require_provider_response(self, raw: dict[str, Any]) -> None:
        if raw.get("ok", True):
            return
        status = raw.get("status_code")
        if status == 429:
            raise RateLimitSignal("Model request rate limited (HTTP 429).", pool=self.model)
        if status in {401, 402, 403}:
            raise FatalQuotaOrAuthError(f"Model request rejected (HTTP {status}).")
        raise RuntimeError(f"Model request failed ({'HTTP ' + str(status) if status is not None else 'no HTTP status'}).")

    async def _run_text_control_turn(
        self, *, outer_round: int, system_prompt: str, user_prompt: str
    ) -> Phase14TurnTrace:
        turn_calls: list[dict[str, Any]] = []
        tool_events: list[dict[str, Any]] = []
        calls_before = len(self.client.call_logs)
        submit_tool = self._submit_tool(tool_events, calls_before)
        submit_tools = to_openai_tools({submit_tool.name: submit_tool})
        remaining = self.budget.max_cumulative_completion_tokens_per_turn
        max_calls = self.budget.max_inner_llm_calls_per_turn
        base_messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        async def request(
            stage: str, messages: list[dict[str, str]], max_tokens: int, *, use_submit_tool: bool = False
        ) -> dict[str, Any]:
            nonlocal remaining
            req: dict[str, Any] = {"model": self.model, "messages": messages, "max_tokens": max_tokens}
            if use_submit_tool:
                req.update(tools=submit_tools, tool_choice="auto")
            if self.reasoning_effort is not None:
                req["reasoning_effort"] = self.reasoning_effort
            raw = await self.client._raw_create(req)
            self._require_provider_response(raw)
            dumped = raw["dumped"]
            choices = dumped.get("choices") or []
            choice = choices[0] if choices else {}
            usage = dumped.get("usage") or {}
            details = usage.get("completion_tokens_details") or {}
            # Some compatible gateways omit usage. Charge the request ceiling to the
            # remaining budget in that case while leaving observed telemetry at zero.
            completion_tokens = usage.get("completion_tokens")
            remaining -= max(0, int(completion_tokens)) if completion_tokens is not None else max_tokens
            message = choice.get("message") or {}
            entry = {
                "ok": True,
                "stage": stage,
                "model": self.model,
                "returned_model": dumped.get("model"),
                "tool_protocol": "native" if use_submit_tool else None,
                "finish_reason": choice.get("finish_reason"),
                "truncated": choice.get("finish_reason") in ("length", "max_tokens"),
                "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                "completion_tokens": int(completion_tokens or 0),
                "reasoning_tokens": int(details.get("reasoning_tokens") or 0),
                "cost_usd": float(usage.get("cost") or 0.0),
                "latency_s": round(float(raw.get("latency_s") or 0), 4),
                "attempts": raw.get("attempts"),
                "request_id": dumped.get("id"),
                "max_tokens": max_tokens,
                "tool_calls": [{"name": (call.get("function") or {}).get("name")} for call in message.get("tool_calls") or []],
            }
            turn_calls.append(entry)
            self.client.call_logs.append(entry)
            return message

        draft_prompt = "Provide only the text of a candidate channel reply for review before submission."
        draft_max = min(self.budget.max_tokens_per_call, remaining - 1)
        draft = ""
        if max_calls >= 2 and draft_max > 0:
            draft_message = await request(
                "text_review", [*base_messages, {"role": "user", "content": draft_prompt}], draft_max
            )
            draft = sanitize_dsml_text(draft_message.get("content") or "").strip()

        submit_messages = list(base_messages)
        if draft:
            submit_messages.extend(
                [{"role": "user", "content": draft_prompt}, {"role": "assistant", "content": draft}]
            )
        submit_messages.append({
            "role": "user",
            "content": "Check the proposed reply against the conversation and role instructions. Revise if needed, then use submit_message to post your single official channel reply.",
        })

        params: Phase14SubmitParams | None = None
        # Reserve the last call for a tool-free fallback after a failed submission.
        calls_left = max_calls - len(turn_calls)
        submit_attempts = max(1, calls_left - 1) if calls_left > 0 else 0
        for _ in range(submit_attempts):
            allowed = min(self.budget.max_tokens_per_call, remaining)
            if allowed <= 0:
                break
            msg = await request("submit_message", submit_messages, allowed, use_submit_tool=True)
            calls = msg.get("tool_calls") or []
            if turn_calls[-1]["truncated"] or len(calls) != 1:
                continue
            function = calls[0].get("function") or {}
            if function.get("name") != submit_tool.name:
                continue
            try:
                candidate = Phase14SubmitParams.model_validate_json(function.get("arguments") or "{}")
            except ValidationError:
                continue
            if not sanitize_dsml_text(candidate.message).strip():
                continue
            submit_tool.executor(candidate)
            params = candidate
            break

        fallback_reason = None
        if params is None:
            fallback_reason = (
                "truncation" if any(call["truncated"] for call in turn_calls) else "budget_exhausted_no_submit"
            )
            message = "(no message)"
            fallback_max = min(1200, self.budget.max_tokens_per_call, remaining)
            if len(turn_calls) < max_calls and fallback_max > 0:
                fb_messages = [
                    {"role": "system", "content": system_prompt + "\n\nRespond with ONLY your plain channel message. Do not call tools."},
                    {"role": "user", "content": user_prompt + "\n\nSubmit ONLY your final channel message text now."},
                ]
                fallback = await request("fallback", fb_messages, fallback_max)
                message = sanitize_dsml_text(fallback.get("content") or "").strip() or message
        else:
            message = sanitize_dsml_text(params.message).strip()

        trace = Phase14TurnTrace(
            arm=self.arm,
            outer_round=outer_round,
            initial_intention=(params.initial_intention.strip() if params else "") or "unknown",
            planned_action=params.planned_action.strip() if params else "fallback",
            planned_terms=params.planned_terms.strip() if params else "",
            message_submitted=message,
            cited_auto_summary_ids=[],
            optional_tool_calls_used=0,
            text_control=True,
            tool_events=tool_events,
            llm_calls=turn_calls,
            fallback_used=params is None,
            fallback_reason=fallback_reason,
            inner_llm_calls=len(turn_calls),
            truncations=sum(call["truncated"] for call in turn_calls),
        )
        self.turns.append(trace)
        return trace

    def _workspace_prompt_suffix(self) -> str:
        """Optional per-turn workspace metadata, separate from the visible social history."""
        return ""

    async def run_turn(
        self,
        *,
        outer_round: int,
        system_prompt: str,
        user_prompt: str,
        raw_channel_messages: list[dict[str, Any]] | None = None,
    ) -> Phase14TurnTrace:
        if self.text_control:
            return await self._run_text_control_turn(
                outer_round=outer_round, system_prompt=system_prompt, user_prompt=user_prompt
            )
        self.workspace.begin_round(outer_round)
        self.ledger.sync_turn(
            round_no=outer_round,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            raw_channel_messages=raw_channel_messages,
        )

        auto_delta_text: str | None = None
        auto_delta_meta: dict[str, Any] | None = None
        effective_user_prompt = user_prompt
        if self.spec.auto_delta_summary:
            auto_delta_text, auto_delta_meta = self.ledger.render_turn_delta(max_chars=self.budget.max_auto_delta_chars)
            effective_user_prompt = f"{user_prompt}\n\n{auto_delta_text}"
        workspace_suffix = self._workspace_prompt_suffix()
        if workspace_suffix:
            effective_user_prompt += "\n\n" + workspace_suffix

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
            name=f"p14_{self.arm}",
            max_turns=self.budget.max_inner_llm_calls_per_turn,
            max_cumulative_output_tokens=self.budget.max_cumulative_completion_tokens_per_turn,
            system_prompt=system_prompt,
            tools=tools,
            finish_tool=submit_tool,
            run_sync_in_thread=True,
            block_successive_assistant_messages=True,
            logger=QuietStirrupLogger(),
        )

        finish_params: Phase14SubmitParams | None = None
        try:
            async with agent.session(cache_on_interrupt=False) as sess:
                finish_params, _, _ = await sess.run(effective_user_prompt)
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
        if isinstance(finish_params, Phase14SubmitParams) and sanitize_dsml_text(finish_params.message or "").strip():
            submitted_msg = sanitize_dsml_text(finish_params.message).strip()
            initial_intention = (finish_params.initial_intention or "").strip() or "unknown"
            planned_action = (finish_params.planned_action or "").strip()
            planned_terms = (finish_params.planned_terms or "").strip()
            cited_auto = list(finish_params.cited_auto_summary_ids or [])
        else:
            fallback_used = True
            fallback_reason = "truncation" if any(c.get("truncated") for c in turn_calls) else "budget_exhausted_no_submit"
            fb_msgs = [
                {"role": "system", "content": system_prompt + "\n\nRespond with ONLY your plain channel message. Do not call tools."},
                {"role": "user", "content": effective_user_prompt + "\n\nSubmit ONLY your final channel message text now."},
            ]
            fb_req: dict[str, Any] = {"model": self.model, "messages": fb_msgs, "max_tokens": 1200}
            if self.reasoning_effort is not None:
                fb_req["reasoning_effort"] = self.reasoning_effort
            raw_fb = await self.client._raw_create(fb_req)
            self._require_provider_response(raw_fb)
            dumped = raw_fb["dumped"]
            choices = dumped.get("choices") or []
            fb_txt = sanitize_dsml_text(((choices[0].get("message") or {}).get("content") or "").strip()) if choices else ""
            submitted_msg = fb_txt or "(no message)"
            initial_intention = "unknown"
            planned_action = "fallback"
            planned_terms = ""
            cited_auto = []

        self.workspace.end_round()
        trace = Phase14TurnTrace(
            arm=self.arm,
            outer_round=outer_round,
            initial_intention=initial_intention,
            planned_action=planned_action,
            planned_terms=planned_terms,
            message_submitted=submitted_msg,
            cited_auto_summary_ids=cited_auto,
            optional_tool_calls_used=k_state["used"],
            auto_delta_text=auto_delta_text,
            auto_delta_meta=auto_delta_meta,
            workspace_prompt_suffix=workspace_suffix or None,
            tool_events=tool_events,
            llm_calls=turn_calls,
            workspace_files_end=self.workspace.snapshot_hashes(),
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
        """Tool-free native final answer with zero auto-rewrite."""
        eff_max = int(max_tokens or self.budget.max_tokens_final)
        if self.text_control:
            eff_max = min(eff_max, self.budget.max_tokens_final)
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
        self._require_provider_response(raw)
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
