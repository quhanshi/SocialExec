"""SocialRSI Phase 12: unified pure-Python Stirrup turn driver across all 4 experimental arms."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any

from pydantic import BaseModel, Field
from stirrup import Agent, Tool, ToolResult, ToolUseCountMetadata

from socialrsi.env import ModelCredentials
from socialrsi.agents.stirrup_driver import GatewayStirrupClient, QuietStirrupLogger
from socialrsi.adapters.models.sanitization import sanitize_dsml_text
from socialrsi.phase12.tools import (
    AnalyzeOptionsParams,
    Phase12Arm,
    Phase12SubmitParams,
    Phase12Workspace,
    UpdateStateParams,
)
from socialrsi.phase12.validator import validate_final_answer


class ScratchpadReviewParams(BaseModel):
    draft_message: str = Field(description="Candidate natural-language reply to audit before submission.")
    checklist_notes: str = Field(
        default="",
        description="Brief check of evidence sources, math/deadline/info-gap consistency, and extra commitments.",
    )


@dataclass
class Phase12TurnTrace:
    arm: str
    outer_round: int
    evidence_sources: str
    identification: str
    planned_action: str
    planned_terms: str
    message_submitted: str
    review_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    llm_calls: list[dict[str, Any]] = field(default_factory=list)
    state_snapshot: dict[str, Any] | None = None
    completed_candidates_count: int = 0
    solver_feedback: dict[str, Any] | None = None
    validator_events: list[dict[str, Any]] = field(default_factory=list)
    fallback_used: bool = False
    fallback_reason: str | None = None
    inner_llm_calls: int = 0
    review_count: int = 0
    truncations: int = 0

    def to_record_dict(self) -> dict[str, Any]:
        return {
            "arm": self.arm,
            "outer_round": self.outer_round,
            "evidence_sources": self.evidence_sources,
            "identification": self.identification,
            "planned_action": self.planned_action,
            "planned_terms": self.planned_terms,
            "message_submitted": self.message_submitted,
            "review_calls": self.review_calls,
            "tool_calls": self.tool_calls,
            "llm_calls": self.llm_calls,
            "state_snapshot": self.state_snapshot,
            "completed_candidates_count": self.completed_candidates_count,
            "solver_feedback": self.solver_feedback,
            "validator_events": self.validator_events,
            "fallback_used": self.fallback_used,
            "fallback_reason": self.fallback_reason,
            "inner_llm_calls": self.inner_llm_calls,
            "review_count": self.review_count,
            "truncations": self.truncations,
        }


class Phase12TurnDriver:
    """Unified pure-Python turn driver guaranteeing identical model, budget, and SKILL across Phase 12 arms."""

    def __init__(
        self,
        *,
        creds: ModelCredentials,
        model: str,
        arm: Phase12Arm,
        reasoning_effort: str | None = "low",
        max_tokens: int = 16384,
        max_inner_steps: int = 7,
        max_guard_revisions: int = 1,
    ) -> None:
        self.creds = creds
        self.model = model
        self.arm = arm
        self.reasoning_effort = reasoning_effort
        self.max_tokens = max_tokens
        self.max_inner_steps = max_inner_steps
        self.max_guard_revisions = max_guard_revisions
        self.workspace = Phase12Workspace(arm=arm)
        self.turns: list[Phase12TurnTrace] = []
        self.final_answer_audit: dict[str, Any] | None = None
        self.client = GatewayStirrupClient(
            creds=creds,
            model=model,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
            tool_protocol="native",
        )

    @property
    def registered_tool_names(self) -> list[str]:
        if self.arm == "P12_skill":
            return ["scratchpad_review", "submit_message"]
        if self.arm == "P12_state":
            return ["update_state", "scratchpad_review", "submit_message"]
        return ["update_state", "analyze_options", "scratchpad_review", "submit_message"]

    async def aclose(self) -> None:
        await self.client.aclose()

    def _build_tools(
        self,
        *,
        outer_round: int,
        system_prompt: str,
        user_prompt: str,
        review_trace: list[dict[str, Any]],
        tool_trace: list[dict[str, Any]],
        validator_events: list[dict[str, Any]],
        submission_override: dict[str, Any],
    ) -> tuple[list[Tool[Any, ToolUseCountMetadata]], Tool[Phase12SubmitParams, ToolUseCountMetadata]]:
        guard_state = {"revisions_used": 0, "original_draft": None, "trigger_reasons": []}

        def _review(params: ScratchpadReviewParams) -> ToolResult[ToolUseCountMetadata]:
            rec = {
                "step": len(review_trace) + 1,
                "draft_message": params.draft_message,
                "checklist_notes": params.checklist_notes,
            }
            review_trace.append(rec)
            return ToolResult(
                content=(
                    f"Scratchpad check #{rec['step']} logged ({len((params.draft_message or '').split())} words). "
                    "Verify draft matches planned stance, reply window, and inventory conservation, then call `submit_message`."
                ),
                success=True,
                metadata=ToolUseCountMetadata(),
            )

        review_tool = Tool[ScratchpadReviewParams, ToolUseCountMetadata](
            name="scratchpad_review",
            description="Text-only scratchpad to audit draft message consistency before calling submit_message.",
            parameters=ScratchpadReviewParams,
            executor=_review,
        )

        def _submit(params: Phase12SubmitParams) -> ToolResult[ToolUseCountMetadata]:
            clean_msg = sanitize_dsml_text(params.message or "").strip()
            if not clean_msg:
                return ToolResult(content="ERROR: message must be non-empty.", success=False, metadata=ToolUseCountMetadata())
            clean_params = params.model_copy(update={"message": clean_msg})
            vres = self.workspace.validate_submission(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                round_no=outer_round,
                params=clean_params,
            )
            ev = {
                "attempt": len(validator_events) + 1,
                "mode": vres.mode,
                "ok": vres.ok,
                "hard_conflicts": vres.hard_conflicts,
                "advisories": vres.advisories,
                "draft_message": clean_msg,
                "planned_action": clean_params.planned_action,
                "planned_terms": clean_params.planned_terms,
                "fallback_used": False,
                "actual_message": clean_msg,
            }

            if self.arm == "P12_guard" and not vres.ok:
                reasons = [c["code"] for c in vres.hard_conflicts]
                if guard_state["revisions_used"] < self.max_guard_revisions:
                    guard_state["revisions_used"] += 1
                    guard_state["original_draft"] = clean_msg
                    guard_state["trigger_reasons"] = reasons
                    ev["action"] = "rejected_for_revision"
                    validator_events.append(ev)
                    return ToolResult(
                        content=(
                            "PRE-SUBMIT VALIDATION FAILED — revise your draft once and call `submit_message` again.\n"
                            f"Conflicts: {vres.recommended_fix}\n"
                            "Fix the conflict directly (or align planned_action/planned_terms with a valid protocol move)."
                        ),
                        success=False,
                        metadata=ToolUseCountMetadata(),
                    )
                # Budget exhausted: deterministic explainable fallback so unconfirmed deal cannot pass
                fb_msg = self.workspace.make_fallback(params=clean_params, hard_conflicts=vres.hard_conflicts)
                ev["action"] = "fallback_replaced"
                ev["fallback_used"] = True
                ev["actual_message"] = fb_msg
                ev["original_draft"] = guard_state["original_draft"] or clean_msg
                validator_events.append(ev)
                submission_override["message"] = fb_msg
                submission_override["fallback_used"] = True
                submission_override["fallback_reason"] = f"guard_fallback:{','.join(reasons)}"
                return ToolResult(
                    content=f"submitted_with_fallback ({','.join(reasons)})",
                    success=True,
                    metadata=ToolUseCountMetadata(),
                )

            ev["action"] = "passed_after_revision" if guard_state["revisions_used"] > 0 else "passed"
            if guard_state["original_draft"] is not None:
                ev["original_draft"] = guard_state["original_draft"]
                ev["trigger_reasons"] = guard_state["trigger_reasons"]
            validator_events.append(ev)
            submission_override["message"] = clean_msg
            return ToolResult(content="submitted", success=True, metadata=ToolUseCountMetadata())

        submit_tool = Tool[Phase12SubmitParams, ToolUseCountMetadata](
            name="submit_message",
            description="Submit your structured plan and single official channel message (<=120 words) for this round.",
            parameters=Phase12SubmitParams,
            executor=_submit,
        )

        tools: list[Tool[Any, ToolUseCountMetadata]] = []
        if self.arm in ("P12_state", "P12_solver", "P12_guard"):
            def _update_state(params: UpdateStateParams) -> ToolResult[ToolUseCountMetadata]:
                st = self.workspace.refresh_state(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    round_no=outer_round,
                    updates=params,
                )
                summary = st.to_summary_dict()
                tool_trace.append({"tool": "update_state", "input": params.model_dump(), "output": summary})
                return ToolResult(
                    content=json.dumps(summary, ensure_ascii=False),
                    success=True,
                    metadata=ToolUseCountMetadata(),
                )

            tools.append(
                Tool[UpdateStateParams, ToolUseCountMetadata](
                    name="update_state",
                    description="Sync visible protocol window, standing offers, partner claims, and verified env constraints.",
                    parameters=UpdateStateParams,
                    executor=_update_state,
                )
            )

        if self.arm in ("P12_solver", "P12_guard"):
            def _analyze_options(params: AnalyzeOptionsParams) -> ToolResult[ToolUseCountMetadata]:
                fb = self.workspace.run_solver(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    round_no=outer_round,
                    extra_candidates=[c.model_dump() for c in params.extra_candidates] if params.extra_candidates else None,
                )
                tool_trace.append({"tool": "analyze_options", "input": params.model_dump(), "output": fb})
                return ToolResult(
                    content=json.dumps(fb, ensure_ascii=False),
                    success=True,
                    metadata=ToolUseCountMetadata(),
                )

            tools.append(
                Tool[AnalyzeOptionsParams, ToolUseCountMetadata](
                    name="analyze_options",
                    description="Complete representative allocations and return feasibility, dealability, inquiry value, and sensitivity feedback.",
                    parameters=AnalyzeOptionsParams,
                    executor=_analyze_options,
                )
            )

        tools.append(review_tool)
        return tools, submit_tool

    async def run_negotiation_turn(
        self,
        *,
        outer_round: int,
        system_prompt: str,
        user_prompt: str,
    ) -> Phase12TurnTrace:
        # Ensure workspace state reflects the latest visible channel before model acts
        base_state = self.workspace.refresh_state(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            round_no=outer_round,
        )
        effective_user_prompt = user_prompt
        if self.arm in ("P12_state", "P12_solver", "P12_guard"):
            effective_user_prompt = f"{user_prompt}\n\n{base_state.render_prompt_block()}"

        review_trace: list[dict[str, Any]] = []
        tool_trace: list[dict[str, Any]] = []
        validator_events: list[dict[str, Any]] = []
        submission_override: dict[str, Any] = {}
        calls_before = len(self.client.call_logs)

        tools, submit_tool = self._build_tools(
            outer_round=outer_round,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            review_trace=review_trace,
            tool_trace=tool_trace,
            validator_events=validator_events,
            submission_override=submission_override,
        )

        agent = Agent(
            client=self.client,
            name=f"p12_{self.arm}",
            max_turns=self.max_inner_steps,
            system_prompt=system_prompt,
            tools=tools,
            finish_tool=submit_tool,
            run_sync_in_thread=True,
            block_successive_assistant_messages=True,
            logger=QuietStirrupLogger(),
        )

        finish_params: Phase12SubmitParams | None = None
        async with agent.session(cache_on_interrupt=False) as sess:
            finish_params, _, _ = await sess.run(effective_user_prompt)

        turn_calls = self.client.call_logs[calls_before:]
        fallback_used = bool(submission_override.get("fallback_used", False))
        fallback_reason: str | None = submission_override.get("fallback_reason")

        if isinstance(finish_params, Phase12SubmitParams) and (submission_override.get("message") or finish_params.message.strip()):
            submitted_msg = str(submission_override.get("message") or finish_params.message).strip()
            evidence_sources = finish_params.evidence_sources.strip()
            identification = finish_params.identification.strip()
            planned_action = finish_params.planned_action.strip()
            planned_terms = finish_params.planned_terms.strip()
        else:
            fallback_used = True
            fallback_reason = "truncation" if any(c.get("truncated") for c in turn_calls) else "budget_exhausted_no_submit"
            fb_msgs = [
                {
                    "role": "system",
                    "content": system_prompt + "\n\nRespond with ONLY your plain channel message (<=120 words). Do not call tools.",
                },
                {"role": "user", "content": effective_user_prompt + "\n\nSubmit ONLY your final negotiation message text now."},
            ]
            fb_req: dict[str, Any] = {"model": self.model, "messages": fb_msgs, "max_tokens": 1200}
            if self.reasoning_effort is not None:
                fb_req["reasoning_effort"] = self.reasoning_effort
            raw_fb = await self.client._raw_create(fb_req)
            dumped = raw_fb["dumped"]
            choices = dumped.get("choices") or []
            fb_txt = sanitize_dsml_text(((choices[0].get("message") or {}).get("content") or "").strip()) if choices else ""
            submitted_msg = fb_txt or "(no message)"
            evidence_sources = identification = planned_action = planned_terms = ""
            # In guard mode, even fallback text cannot bypass pre-submit commitment check
            if self.arm == "P12_guard":
                fb_params = Phase12SubmitParams(message=submitted_msg, planned_action="fallback")
                vres = self.workspace.validate_submission(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    round_no=outer_round,
                    params=fb_params,
                    mode="enforce",
                )
                if not vres.ok:
                    submitted_msg = self.workspace.make_fallback(params=fb_params, hard_conflicts=vres.hard_conflicts)
                    fallback_reason = f"{fallback_reason}+guard_fallback"

        trace = Phase12TurnTrace(
            arm=self.arm,
            outer_round=outer_round,
            evidence_sources=evidence_sources,
            identification=identification,
            planned_action=planned_action,
            planned_terms=planned_terms,
            message_submitted=submitted_msg,
            review_calls=review_trace,
            tool_calls=tool_trace,
            llm_calls=turn_calls,
            state_snapshot=self.workspace.last_state.to_summary_dict() if self.workspace.last_state else None,
            completed_candidates_count=len(self.workspace.last_candidates),
            solver_feedback=self.workspace.last_feedback,
            validator_events=validator_events,
            fallback_used=fallback_used,
            fallback_reason=fallback_reason,
            inner_llm_calls=len(turn_calls),
            review_count=len(review_trace),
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
        raw_text = sanitize_dsml_text(msg.get("content") or "")

        # Refresh final visible state from final_answer user_content (which includes full channel history)
        final_state = self.workspace.refresh_state(
            system_prompt=system_prompt,
            user_prompt=user_content,
            round_no=(self.turns[-1].outer_round + 1) if self.turns else 1,
        )
        eff_mode = "enforce" if self.arm == "P12_guard" else "advisory"
        final_text, audit = validate_final_answer(
            state=final_state,
            raw_final_answer=raw_text,
            mode=eff_mode,
        )
        self.final_answer_audit = audit
        return {
            "text": final_text,
            "cost_usd": float(usage.get("cost") or 0.0),
            "meta": {
                "finish_reason": choice.get("finish_reason"),
                "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                "completion_tokens": int(usage.get("completion_tokens") or 0),
                "reasoning_tokens": int(ctd.get("reasoning_tokens") or 0),
                "latency_s": round(raw["latency_s"], 4),
                "final_answer_audit": audit,
            },
        }
