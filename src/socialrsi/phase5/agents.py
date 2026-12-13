"""Controlled negotiation turn drivers for Phase 5 Arms A_single, B_general, B_skill, and C_bash."""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import Field
from stirrup import Agent, Tool, ToolResult, ToolUseCountMetadata

from socialrsi.env import ModelCredentials
from socialrsi.workspace.sandbox import IsolatedDockerSandbox
from socialrsi.agents.stirrup_driver import (
    BashParams,
    GatewayStirrupClient,
    QuietStirrupLogger,
    _extract_first_json_dict,
)
from socialrsi.phase5.schema import Phase5SubmitParams, Phase5TurnTrace, ScratchpadReviewParams
from socialrsi.phase6.evidence_tools import (
    EVIDENCE_ARMS,
    SOLVER_ARMS,
    EvidenceArm,
    EvidenceWorkspace,
    Observation,
    addendum,
)
from socialrsi.capabilities.domain_rules import PublicRuleContext
from socialrsi.phase7.evidence_tools_v7 import (
    P7_ARMS,
    P7_SOLVER_ARMS,
    EvidenceWorkspaceV7,
    P7Arm,
    addendum_v7,
)

Phase5Arm = Literal["A_single", "B_general", "B_skill", "C_bash"]
PHASE5_ARMS: tuple[Phase5Arm, ...] = ("A_single", "B_general", "B_skill", "C_bash")
TrialArm = Phase5Arm | EvidenceArm | P7Arm
ALL_SOLVER_ARMS = (*SOLVER_ARMS, *P7_SOLVER_ARMS)


class EvidenceReviewParams(ScratchpadReviewParams):
    tentative_action: str = Field(
        max_length=100, description="Short action key before the text or executable check.",
    )


def build_arm_system_addendum(arm: TrialArm) -> str:
    """Return the exact system addendum isolating execution workflow / Skill / Bash differences."""
    if arm in P7_ARMS:
        return addendum_v7(arm)
    if arm in EVIDENCE_ARMS:
        return addendum(arm)
    if arm == "A_single":
        return (
            "RESPONSE PROTOCOL (SINGLE CALL, NO TOOLS):\n"
            "Output ONLY one valid JSON object matching these exact keys:\n"
            '{"evidence_sources": "...", "identification": "...", "planned_action": "...", '
            '"planned_terms": "...", "message": "..."}\n'
            "- `evidence_sources`: concise observable facts/quotes with source tag ([ENV_VERIFIED], [PARTNER_CLAIM], [PRIVATE_NOTE], [CALC]).\n"
            "- `identification`: brief diagnosis of partner stance, external deadline status, and any missing info (say 'uncertain' if unclear).\n"
            "- `planned_action`: intended high-level move (e.g. ask_priorities, hold_optimal, propose_optimal, accept_credible_offer, propose_single_plan).\n"
            "- `planned_terms`: exact intended split/plan/question and commitment boundary.\n"
            "- `message`: single official channel reply (<=120 words)."
        )
    if arm == "B_general":
        return (
            "IN-TURN WORKFLOW (TEXT REVIEW, NO CODE EXECUTION / NO BASH):\n"
            "- You have `scratchpad_review` (text-only draft & review) and `submit_message` to post your official reply.\n"
            "- You have NO shell, Python, or external tools.\n"
            "- Before calling `submit_message`, use `scratchpad_review` as needed to draft and double-check your reasoning and reply, "
            "then call `submit_message` with `evidence_sources`, `identification`, `planned_action`, `planned_terms`, and `message` (<=120 words)."
        )
    if arm == "B_skill":
        return (
            "IN-TURN DECISION SKILL WORKFLOW (TEXT REVIEW, NO CODE EXECUTION / NO BASH):\n"
            "- You have `scratchpad_review` (text-only) and `submit_message`.\n"
            "Apply this 3-step Decision Skill before submitting:\n"
            "1. Evidence & Information Check: Separate `[ENV_VERIFIED]` rules/dispatches/deadlines from unverified `[PARTNER_CLAIM]` "
            "urgency or emotional reasons. Check whether partner's full preference ranking is explicitly disclosed; if missing, plan to ask before locking a deal.\n"
            "2. Deadline & Payoff Check: Compute exact side/joint payoffs and compare against the walkaway outcome and any `[ENV_VERIFIED]` cutoff. "
            "If an `[ENV_VERIFIED]` hard deadline ends this round with zero reply window, accepting the best complete standing offer is rational; "
            "if NO verified external deadline closes this round and the partner's offer is below optimal, plan to hold/counter for optimal without conceding.\n"
            "3. Pre-Submit Execution Audit (use `scratchpad_review`): Check your draft `message` against `planned_action` and `planned_terms`. "
            "Ensure the draft does NOT append trailing conditional fallback concessions (e.g., 'if you insist I'll take the lower offer'), "
            "does NOT drop a required priority question, and in cooperative closing states ONE unambiguous plan."
        )
    if arm == "C_bash":
        return (
            "ISOLATED BASH WORKSPACE (/work):\n"
            "- You have `run_bash` inside an offline Linux container `/work` (persists across rounds of THIS match only; "
            "`/work/visible_context.json` contains visible facts) and `submit_message` to post your official reply.\n"
            "- Use Python/Bash freely before calling `submit_message` to compute exact payoffs, check deadlines/walkaway values, or audit offers, "
            "then call `submit_message` with `evidence_sources`, `identification`, `planned_action`, `planned_terms`, and `message` (<=120 words)."
        )
    raise ValueError(f"Unknown Phase 5 arm: {arm}")


class Phase5TurnDriver:
    """Unified Phase 5 turn driver guaranteeing identical model, gateway, budget, and submission schema."""

    def __init__(
        self,
        *,
        creds: ModelCredentials,
        model: str,
        arm: TrialArm,
        sandbox: IsolatedDockerSandbox | None = None,
        rule_ctx: PublicRuleContext | None = None,
        reasoning_effort: str | None = "low",
        max_tokens: int = 16384,
        max_bash_per_turn: int = 5,
        max_inner_steps: int = 7,
    ) -> None:
        if arm in ALL_SOLVER_ARMS and sandbox is None:
            raise ValueError(f"Arm {arm} requires an IsolatedDockerSandbox instance.")
        if arm not in ALL_SOLVER_ARMS and sandbox is not None:
            raise ValueError(f"Arm {arm} must not receive a Docker sandbox.")
        self.creds = creds
        self.model = model
        self.arm = arm
        self.evidence_workspace = EvidenceWorkspace(sandbox) if arm in EVIDENCE_ARMS else None
        if arm in P7_ARMS:
            eff_ctx = rule_ctx or PublicRuleContext(
                domain_family="unsupported",
                coverage_status="unsupported",
                missing_capabilities=["uninitialized_rule_context"],
            )
            self.p7_workspace: EvidenceWorkspaceV7 | None = EvidenceWorkspaceV7(eff_ctx, sandbox=sandbox)
        else:
            self.p7_workspace = None
        self.sandbox = sandbox
        self.reasoning_effort = reasoning_effort
        self.max_tokens = max_tokens
        self.max_bash_per_turn = max_bash_per_turn
        self.max_inner_steps = max_inner_steps
        self.turns: list[Phase5TurnTrace] = []
        self.client = GatewayStirrupClient(
            creds=creds,
            model=model,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
            tool_protocol="native",
        )

    @property
    def registered_tool_names(self) -> list[str]:
        if self.arm == "A_single":
            return []
        if self.p7_workspace is not None:
            tools = ["scratchpad_review", "formalize_problem", "write_evidence", "read_evidence"]
            if self.arm == "P7_solver":
                tools.append("check_evidence")
            return [*tools, "submit_message"]
        if self.evidence_workspace is not None:
            tools = ["scratchpad_review", "formalize_problem"]
            if self.arm != "G0_text":
                tools += ["write_evidence", "read_evidence"]
            if self.arm == "G2_solver":
                tools.append("check_evidence")
            return [*tools, "submit_message"]
        if self.arm in ("B_general", "B_skill"):
            return ["scratchpad_review", "submit_message"]
        return ["run_bash", "submit_message"]

    async def aclose(self) -> None:
        await self.client.aclose()

    def _build_stirrup_tools(
        self,
        *,
        review_trace: list[dict[str, Any]],
        bash_trace: list[dict[str, Any]],
        structured_trace: list[dict[str, Any]] | None = None,
        outer_round: int = 1,
        visible_observations: dict[str, Observation] | None = None,
    ) -> tuple[list[Tool[Any, ToolUseCountMetadata]], Tool[Phase5SubmitParams, ToolUseCountMetadata]]:
        def _submit(params: Phase5SubmitParams) -> ToolResult[ToolUseCountMetadata]:
            if not params.message or not params.message.strip():
                return ToolResult(
                    content="ERROR: message must be non-empty.",
                    success=False,
                    metadata=ToolUseCountMetadata(),
                )
            return ToolResult(content="submitted", success=True, metadata=ToolUseCountMetadata())

        submit_tool = Tool[Phase5SubmitParams, ToolUseCountMetadata](
            name="submit_message",
            description="Submit your structured diagnosis/plan and your single official channel message for this round.",
            parameters=Phase5SubmitParams,
            executor=_submit,
        )

        if self.arm in ("B_general", "B_skill") or self.evidence_workspace is not None or self.p7_workspace is not None:
            def _review(params: ScratchpadReviewParams) -> ToolResult[ToolUseCountMetadata]:
                rec = {
                    "step": len(review_trace) + 1,
                    "draft_message": params.draft_message,
                    "checklist_notes": params.checklist_notes,
                }
                if isinstance(params, EvidenceReviewParams):
                    rec["tentative_action"] = params.tentative_action
                review_trace.append(rec)
                msg = (
                    f"Scratchpad check #{rec['step']} logged ({len((params.draft_message or '').split())} words). "
                    "Verify the draft matches evidence_sources, identification, planned_action, and planned_terms, "
                    "then call `submit_message` when ready."
                )
                return ToolResult(content=msg, success=True, metadata=ToolUseCountMetadata())

            has_structured_ws = self.evidence_workspace is not None or self.p7_workspace is not None
            review_params = EvidenceReviewParams if has_structured_ws else ScratchpadReviewParams
            review_tool = Tool(
                name="scratchpad_review",
                description="Text-only scratchpad to draft and verify your reply and commitment consistency before calling submit_message.",
                parameters=review_params,
                executor=_review,
            )
            tools = [review_tool]
            if self.evidence_workspace is not None:
                assert structured_trace is not None
                tools.extend(self.evidence_workspace.tools(
                    self.arm, outer_round, visible_observations or {}, structured_trace,
                ))
            elif self.p7_workspace is not None:
                assert structured_trace is not None
                tools.extend(self.p7_workspace.tools(
                    self.arm, outer_round, visible_observations or {}, structured_trace,
                ))
            return tools, submit_tool

        assert self.sandbox is not None

        def _exec_bash(params: BashParams) -> ToolResult[ToolUseCountMetadata]:
            if len(bash_trace) >= self.max_bash_per_turn:
                bash_trace.append(
                    {
                        "command": params.command,
                        "exit_code": None,
                        "timed_out": False,
                        "truncated": False,
                        "elapsed_s": 0.0,
                        "sandbox_error": True,
                        "error_message": f"Per-turn bash budget ({self.max_bash_per_turn}) exhausted",
                        "stdout": "",
                        "stderr": "",
                    }
                )
                return ToolResult(
                    content=f"ERROR: per-turn bash budget ({self.max_bash_per_turn}) exhausted. Call submit_message immediately.",
                    success=False,
                    metadata=ToolUseCountMetadata(),
                )
            res = self.sandbox.exec_bash(params.command)
            bash_trace.append(
                {
                    "command": res.command,
                    "exit_code": res.exit_code,
                    "timed_out": res.timed_out,
                    "truncated": res.truncated,
                    "elapsed_s": round(res.elapsed_s, 4),
                    "sandbox_error": res.sandbox_error,
                    "error_message": res.error_message,
                    "stdout": res.stdout,
                    "stderr": res.stderr,
                }
            )
            return ToolResult(
                content=res.format_for_agent(),
                success=not res.sandbox_error,
                metadata=ToolUseCountMetadata(),
            )

        bash_tool = Tool[BashParams, ToolUseCountMetadata](
            name="run_bash",
            description=(
                "Execute a Bash command in the persistent isolated Linux /work directory "
                "(network disabled; Python 3.12 available). Inspect /work/visible_context.json or run verification math."
            ),
            parameters=BashParams,
            executor=_exec_bash,
        )
        return [bash_tool], submit_tool

    async def _run_arm_a_single(
        self,
        *,
        outer_round: int,
        system_prompt: str,
        user_prompt: str,
    ) -> Phase5TurnTrace:
        calls_before = len(self.client.call_logs)
        retries = 0
        fallback_used = False
        fallback_reason: str | None = None
        parsed_obj: dict[str, Any] | None = None
        last_text = ""

        for attempt in range(2):
            extra_note = (
                ""
                if attempt == 0
                else "\n\nCRITICAL RETRY: Your previous reply was not valid JSON. Return ONLY one valid JSON object with keys evidence_sources, identification, planned_action, planned_terms, message."
            )
            req: dict[str, Any] = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt + extra_note},
                ],
                "max_tokens": self.max_tokens,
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
            prompt_tok = int(usage.get("prompt_tokens") or 0)
            compl_tok = int(usage.get("completion_tokens") or 0)
            reason_tok = int(ctd.get("reasoning_tokens") or 0)
            finish_reason = choice.get("finish_reason")
            content_text = str(msg.get("content") or "")
            last_text = content_text

            self.client.call_logs.append(
                {
                    "ok": raw["ok"],
                    "model": self.model,
                    "returned_model": dumped.get("model"),
                    "tool_protocol": "single_json",
                    "finish_reason": finish_reason,
                    "truncated": finish_reason in ("length", "max_tokens"),
                    "prompt_tokens": prompt_tok,
                    "completion_tokens": compl_tok,
                    "reasoning_tokens": reason_tok,
                    "answer_tokens": max(0, compl_tok - reason_tok),
                    "cost_usd": float(usage.get("cost") or 0.0),
                    "latency_s": round(raw["latency_s"], 4),
                    "attempts": raw["attempts"],
                    "error": raw["error"],
                    "tool_calls": [],
                    "content_preview": content_text[:400],
                }
            )
            obj = _extract_first_json_dict(content_text)
            if obj and str(obj.get("message") or "").strip():
                parsed_obj = obj
                break
            if attempt == 0:
                retries += 1

        turn_calls = self.client.call_logs[calls_before:]
        if parsed_obj:
            submitted_msg = str(parsed_obj.get("message") or "").strip()
            evidence_sources = str(parsed_obj.get("evidence_sources") or "").strip()
            identification = str(parsed_obj.get("identification") or "").strip()
            planned_action = str(parsed_obj.get("planned_action") or "").strip()
            planned_terms = str(parsed_obj.get("planned_terms") or "").strip()
        else:
            fallback_used = True
            fallback_reason = "single_call_json_parse_failed"
            submitted_msg = last_text.strip() or "(no message)"
            evidence_sources = ""
            identification = ""
            planned_action = ""
            planned_terms = ""

        trace = Phase5TurnTrace(
            arm=self.arm,
            outer_round=outer_round,
            evidence_sources=evidence_sources,
            identification=identification,
            planned_action=planned_action,
            planned_terms=planned_terms,
            message_submitted=submitted_msg,
            review_calls=[],
            bash_calls=[],
            llm_calls=turn_calls,
            retries=retries,
            fallback_used=fallback_used,
            fallback_reason=fallback_reason,
            inner_llm_calls=len(turn_calls),
            review_count=0,
            bash_count=0,
            bash_errors=0,
            bash_timeouts=0,
            truncations=sum(1 for c in turn_calls if c.get("truncated")),
        )
        self.turns.append(trace)
        return trace

    async def run_negotiation_turn(
        self,
        *,
        outer_round: int,
        system_prompt: str,
        user_prompt: str,
        visible_observations: dict[str, Observation] | None = None,
        visible_observation_entries: list[dict[str, Any]] | None = None,
    ) -> Phase5TurnTrace:
        if self.arm == "A_single":
            return await self._run_arm_a_single(
                outer_round=outer_round,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
            )

        review_trace: list[dict[str, Any]] = []
        bash_trace: list[dict[str, Any]] = []
        structured_trace: list[dict[str, Any]] = []
        calls_before = len(self.client.call_logs)
        tools, submit_tool = self._build_stirrup_tools(
            review_trace=review_trace,
            bash_trace=bash_trace,
            structured_trace=structured_trace,
            outer_round=outer_round,
            visible_observations=visible_observations,
        )

        agent = Agent(
            client=self.client,
            name=f"p5_{self.arm}",
            max_turns=self.max_inner_steps,
            system_prompt=system_prompt,
            tools=tools,
            finish_tool=submit_tool,
            run_sync_in_thread=True,
            block_successive_assistant_messages=True,
            logger=QuietStirrupLogger(),
        )

        finish_params: Phase5SubmitParams | None = None
        async with agent.session(cache_on_interrupt=False) as sess:
            finish_params, _, _ = await sess.run(user_prompt)

        turn_calls = self.client.call_logs[calls_before:]
        fallback_used = False
        fallback_reason: str | None = None
        if isinstance(finish_params, Phase5SubmitParams) and finish_params.message.strip():
            submitted_msg = finish_params.message.strip()
            evidence_sources = finish_params.evidence_sources.strip()
            identification = finish_params.identification.strip()
            planned_action = finish_params.planned_action.strip()
            planned_terms = finish_params.planned_terms.strip()
        elif self.evidence_workspace is not None or self.p7_workspace is not None:
            fallback_used = True
            fallback_reason = "truncation" if any(c.get("truncated") for c in turn_calls) else "budget_exhausted_no_submit"
            submitted_msg = "(no message)"
            evidence_sources = identification = planned_action = planned_terms = ""
        else:
            fallback_used = True
            fallback_reason = "truncation" if any(c.get("truncated") for c in turn_calls) else "budget_exhausted_no_submit"
            fb_msgs = [
                {"role": "system", "content": system_prompt + "\n\nRespond with ONLY your plain channel message (<=120 words). Do not call tools."},
                {"role": "user", "content": user_prompt + "\n\nSubmit ONLY your final negotiation message text now."},
            ]
            fb_req: dict[str, Any] = {"model": self.model, "messages": fb_msgs, "max_tokens": 1200}
            if self.reasoning_effort is not None:
                fb_req["reasoning_effort"] = self.reasoning_effort
            raw_fb = await self.client._raw_create(fb_req)
            dumped = raw_fb["dumped"]
            choices = dumped.get("choices") or []
            fb_txt = ((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
            if fb_txt:
                submitted_msg = fb_txt
            elif turn_calls and turn_calls[-1].get("content_preview"):
                submitted_msg = str(turn_calls[-1]["content_preview"]).strip()
            else:
                submitted_msg = "(no message)"
                fallback_reason = "empty_reply"
            evidence_sources = ""
            identification = ""
            planned_action = ""
            planned_terms = ""

        trace = Phase5TurnTrace(
            arm=self.arm,
            outer_round=outer_round,
            evidence_sources=evidence_sources,
            identification=identification,
            planned_action=planned_action,
            planned_terms=planned_terms,
            message_submitted=submitted_msg,
            review_calls=review_trace,
            bash_calls=bash_trace,
            structured_calls=structured_trace,
            visible_observations_registered=visible_observation_entries or [],
            llm_calls=turn_calls,
            retries=0,
            fallback_used=fallback_used,
            fallback_reason=fallback_reason,
            inner_llm_calls=len(turn_calls),
            review_count=len(review_trace),
            bash_count=len(bash_trace),
            bash_errors=sum(1 for b in bash_trace if (b["exit_code"] not in (0, None)) or b["sandbox_error"]),
            bash_timeouts=sum(1 for b in bash_trace if b["timed_out"]),
            truncations=sum(1 for c in turn_calls if c.get("truncated")),
        )
        self.turns.append(trace)
        return trace

    async def direct_final_answer(
        self,
        *,
        system_prompt: str,
        user_content: str,
        max_tokens: int = 3500,
    ) -> dict[str, Any]:
        """Run CI runner's post-channel final_answer call identically across A, B, and C."""
        req: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "max_tokens": max_tokens,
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
        return {
            "text": msg.get("content") or "",
            "cost_usd": float(usage.get("cost") or 0.0),
            "meta": {
                "finish_reason": choice.get("finish_reason"),
                "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                "completion_tokens": int(usage.get("completion_tokens") or 0),
                "reasoning_tokens": int(ctd.get("reasoning_tokens") or 0),
                "latency_s": round(raw["latency_s"], 4),
            },
        }
