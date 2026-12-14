"""Self-Refine (Madaan et al., NeurIPS 2023) implemented as a scenario-agnostic TurnMethod.

Single-turn Generate -> Feedback -> Refine loop with zero Python execution and
zero cross-turn private storage. Works identically on chat and multi-tool
scenarios via ScenarioTurnAdapter.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from socialrsi.agents.methods.base import (
    TurnExecutionContext,
    action_specs_to_tool_defs,
    emit_event,
    extract_json_object,
    format_visible_history,
    uses_tool_mode,
)
from socialrsi.agents.registry import ToolBudgetExceededError
from socialrsi.agents.tool_loop import _append_user_instruction
from socialrsi.core.turn_protocol import (
    ScenarioTurnAdapter,
    TurnDecision,
    TurnMethod,
    TurnRuntimeServices,
)

FEEDBACK_SYSTEM = (
    "You are performing a Self-Refine critique step from the current actor's perspective. "
    "You see the actor's legitimate role instructions/constraints, current turn prompt, visible history, "
    "and one unsent candidate draft (or action). "
    "Check whether the draft misses critical unresolved questions, violates role instructions or constraints, "
    "makes unverified assumptions, or risks alienating teammates. "
    'Respond ONLY with a JSON object: {"verdict": "ACCEPT" or "REVISE", "critique": "...", "suggestions": ["..."]}. '
    "Keep the critique concise (under 140 words) and do not invent hidden facts or output tool calls."
)

GENERATE_CHAT_NOTE = (
    "SELF-REFINE DRAFT STEP (private, not posted yet): Produce an initial candidate response "
    "for this turn following the instructions. Return ONLY the candidate message text."
)

REFINE_TEMPLATE = (
    "SELF-REFINE REVISION STEP (private): You produced the following unsent candidate:\n"
    "{draft}\n\n"
    "Self-critique feedback:\n"
    "{feedback}\n\n"
    "Revise your response to address valid feedback while preserving accurate facts and constraints. "
    "Return ONLY your final response."
)


def _parse_feedback(raw_text: str) -> dict[str, Any]:
    parsed = extract_json_object(raw_text)
    if parsed and isinstance(parsed.get("verdict"), str):
        verdict = parsed["verdict"].strip().upper()
        if verdict in ("ACCEPT", "REVISE"):
            return {
                "verdict": verdict,
                "critique": str(parsed.get("critique") or "").strip(),
                "suggestions": [str(s) for s in (parsed.get("suggestions") or []) if str(s).strip()],
                "raw": raw_text,
            }
    upper = str(raw_text or "").upper()
    verdict = "ACCEPT" if ("ACCEPT" in upper and "REVISE" not in upper) else "REVISE"
    return {
        "verdict": verdict,
        "critique": str(raw_text or "").strip()[:800],
        "suggestions": [],
        "raw": raw_text,
    }


@dataclass(frozen=True)
class SelfRefineMethod(TurnMethod):
    """NeurIPS 2023 Self-Refine: Generate -> Feedback -> Refine within each turn."""

    max_refine_iters: int = 1
    version: str = "self_refine_v2.1"

    @property
    def name(self) -> str:
        return "self_refine"

    def manifest(self) -> dict[str, Any]:
        return {
            "method": self.name,
            "version": self.version,
            "max_refine_iters": int(self.max_refine_iters),
            "uses_python": False,
            "cross_turn_memory": False,
        }

    def run_turn(self, adapter: ScenarioTurnAdapter, services: TurnRuntimeServices) -> TurnDecision:
        obs = adapter.observe()
        ctx = TurnExecutionContext(obs=obs, services=services)
        if uses_tool_mode(obs.action_specs):
            return self._run_tool_turn(adapter, ctx)
        return self._run_chat_turn(adapter, ctx)

    def _request_feedback(
        self,
        ctx: TurnExecutionContext,
        *,
        candidate_label: str,
        iter_idx: int,
        tool_summary: str = "",
    ) -> dict[str, Any]:
        obs = ctx.obs
        parts = [
            f"[ACTOR ROLE, OBJECTIVE, AND LEGITIMATE PRIVATE CONSTRAINTS]\n{obs.system_prompt}",
            f"[TURN METADATA]\nSeat: {obs.seat_name} ({obs.seat_role})\nRound {obs.round_no} of {obs.max_rounds}",
        ]
        if obs.visible_messages:
            missing_in_prompt = any(
                str(m.get("text") or "").strip() and str(m.get("text") or "").strip() not in obs.turn_prompt
                for m in obs.visible_messages
            )
            if missing_in_prompt:
                parts.append(f"[VISIBLE CHANNEL HISTORY]\n{format_visible_history(obs.visible_messages)}")
        parts.append(f"[CURRENT TURN PROMPT]\n{obs.turn_prompt}")
        if tool_summary:
            parts.append(f"[OBSERVATIONS FROM YOUR WORKSPACE ACTIONS THIS TURN]\n{tool_summary}")
        parts.append(f"[UNSENT CANDIDATE ACTION/MESSAGE TO CRITIQUE]\n{candidate_label}")
        out = ctx.call_submodel(
            sub_system=FEEDBACK_SYSTEM,
            sub_messages=[{"role": "user", "content": "\n\n".join(parts)}],
            stage=f"self_refine_feedback_{iter_idx}",
        )
        if out.get("tool_calls"):
            raise RuntimeError("Unexpected tool call inside Self-Refine feedback subcall")
        return _parse_feedback(str(out.get("text") or ""))

    def _run_chat_turn(self, adapter: ScenarioTurnAdapter, ctx: TurnExecutionContext) -> TurnDecision:
        obs = ctx.obs
        ctx.report_step(0)
        gen_msgs = _append_user_instruction(obs.messages, GENERATE_CHAT_NOTE)
        gen_out = ctx.call_main(
            system=obs.system_prompt,
            messages=gen_msgs,
            tools=None,
            stage="self_refine_generate",
            reserve_closing=True,
        )
        draft = str(gen_out.get("text") or "").strip()
        ctx.trace.append({"stage": "generate", "draft": draft})
        emit_event(ctx.services, {"kind": "self_refine_generate", "round": obs.round_no, "chars": len(draft)})

        step_idx = 1
        for it in range(max(0, int(self.max_refine_iters))):
            if not draft:
                break
            if not ctx.can_invoke_subcall() or not ctx.can_continue_private():
                ctx.trace.append({"stage": "refine_skipped", "iter": it, "reason": "budget_before_feedback"})
                break
            ctx.report_step(step_idx)
            step_idx += 1
            try:
                fb = self._request_feedback(ctx, candidate_label=draft, iter_idx=it)
            except ToolBudgetExceededError as exc:
                ctx.trace.append({"stage": "refine_skipped", "iter": it, "reason": str(exc)})
                break
            ctx.trace.append({"stage": "feedback", "iter": it, **fb})
            emit_event(
                ctx.services,
                {"kind": "self_refine_feedback", "round": obs.round_no, "iter": it, "verdict": fb["verdict"]},
            )
            if fb["verdict"] == "ACCEPT":
                break
            if not ctx.can_continue_private():
                ctx.trace.append({"stage": "refine_skipped", "iter": it, "reason": "budget_before_refine"})
                break
            ctx.report_step(step_idx)
            step_idx += 1
            fb_text = json.dumps(
                {"verdict": fb["verdict"], "critique": fb["critique"], "suggestions": fb["suggestions"]},
                ensure_ascii=False,
            )
            refine_prompt = REFINE_TEMPLATE.format(draft=draft, feedback=fb_text)
            refine_msgs = _append_user_instruction(obs.messages, refine_prompt)
            try:
                ref_out = ctx.call_main(
                    system=obs.system_prompt,
                    messages=refine_msgs,
                    tools=None,
                    stage=f"self_refine_refine_{it}",
                    reserve_closing=False,
                )
                revised = str(ref_out.get("text") or "").strip()
                changed = bool(revised) and (revised != draft)
                if revised:
                    draft = revised
                ctx.trace.append({"stage": "refine", "iter": it, "changed": changed, "draft": draft})
            except ToolBudgetExceededError as exc:
                ctx.trace.append({"stage": "refine_skipped", "iter": it, "reason": str(exc)})
                break

        if not draft:
            ctx.tracker.step_limit_fallback = True
            ctx.report_step(step_idx)
            close_out = ctx.call_closing(stage="self_refine_closing")
            draft = str(close_out.get("text") or "").strip()
            ctx.trace.append({"stage": "closing", "draft": draft})

        ctx.commit_text_action(adapter, draft)
        return ctx.build_decision(method_name=self.name, final_text=draft, steps_taken=step_idx)

    def _run_tool_turn(self, adapter: ScenarioTurnAdapter, ctx: TurnExecutionContext) -> TurnDecision:
        """Multi-tool Self-Refine: execute work tools, hold turn-ending proposal for feedback & refine."""
        obs = ctx.obs
        specs_by_name = {s.name: s for s in obs.action_specs}
        tool_defs = action_specs_to_tool_defs(obs.action_specs)
        convo = [dict(m) for m in obs.messages]
        tool_summaries: list[str] = []
        awaiting_refine: tuple[int, str] | None = None
        generate_recorded = False
        refine_done = 0
        loop_step = 0

        while True:
            ctx.report_step(loop_step)
            if not ctx.can_continue_private():
                if awaiting_refine is not None:
                    ctx.trace.append(
                        {"stage": "refine_skipped", "iter": awaiting_refine[0], "reason": "budget_before_refine"}
                    )
                    awaiting_refine = None
                break
            try:
                out = ctx.call_main(
                    system=obs.system_prompt,
                    messages=convo,
                    tools=tool_defs,
                    stage=f"self_refine_step_{loop_step}",
                    reserve_closing=True,
                )
            except ToolBudgetExceededError as exc:
                if awaiting_refine is not None:
                    ctx.trace.append({"stage": "refine_skipped", "iter": awaiting_refine[0], "reason": str(exc)})
                    awaiting_refine = None
                break

            calls = out.get("tool_calls") or []
            if not calls:
                candidate_text = str(out.get("text") or "").strip()
                if awaiting_refine is not None:
                    it_idx, prev_desc = awaiting_refine
                    ctx.trace.append(
                        {
                            "stage": "refine",
                            "iter": it_idx,
                            "changed": bool(candidate_text) and (candidate_text != prev_desc),
                            "candidate": candidate_text,
                        }
                    )
                    awaiting_refine = None
                    return ctx.build_decision(
                        method_name=self.name,
                        final_text=candidate_text,
                        steps_taken=loop_step + 1,
                    )

                if not generate_recorded and candidate_text:
                    generate_recorded = True
                    ctx.trace.append({"stage": "generate", "draft": candidate_text})

                if candidate_text and refine_done < self.max_refine_iters:
                    if not ctx.can_invoke_subcall() or not ctx.can_continue_private():
                        ctx.trace.append(
                            {"stage": "refine_skipped", "iter": refine_done, "reason": "budget_before_feedback"}
                        )
                        return ctx.build_decision(
                            method_name=self.name,
                            final_text=candidate_text,
                            steps_taken=loop_step + 1,
                        )
                    try:
                        fb = self._request_feedback(
                            ctx,
                            candidate_label=candidate_text,
                            iter_idx=refine_done,
                            tool_summary="\n".join(tool_summaries[-6:]),
                        )
                    except ToolBudgetExceededError as exc:
                        ctx.trace.append({"stage": "refine_skipped", "iter": refine_done, "reason": str(exc)})
                        return ctx.build_decision(
                            method_name=self.name,
                            final_text=candidate_text,
                            steps_taken=loop_step + 1,
                        )
                    ctx.trace.append({"stage": "feedback", "iter": refine_done, **fb})
                    if fb["verdict"] == "REVISE":
                        awaiting_refine = (refine_done, candidate_text)
                        refine_done += 1
                        convo.append({"role": "assistant", "content": candidate_text})
                        convo.append(
                            {
                                "role": "user",
                                "content": REFINE_TEMPLATE.format(
                                    draft=candidate_text,
                                    feedback=json.dumps(
                                        {"critique": fb["critique"], "suggestions": fb["suggestions"]},
                                        ensure_ascii=False,
                                    ),
                                ),
                            }
                        )
                        loop_step += 1
                        continue
                    refine_done += 1
                return ctx.build_decision(method_name=self.name, final_text=candidate_text, steps_taken=loop_step + 1)

            convo.append({"role": "assistant", "content": out.get("text", ""), "tool_calls": calls})
            results: list[dict[str, str]] = []

            if awaiting_refine is not None:
                it_idx, prev_desc = awaiting_refine
                new_desc = "; ".join(
                    f"{tc.get('name')}({json.dumps(tc.get('input') or {}, ensure_ascii=False)})" for tc in calls
                )
                ctx.trace.append(
                    {
                        "stage": "refine",
                        "iter": it_idx,
                        "changed": new_desc != prev_desc,
                        "candidate": new_desc,
                    }
                )
                awaiting_refine = None

            for tc in calls:
                tc_id = str(tc["id"])
                if awaiting_refine is not None:
                    # Finish the tool protocol without executing siblings of a rejected draft.
                    results.append({"id": tc_id, "content": "Skipped: a new decision is required after REVISE."})
                    continue
                name = str(tc["name"])
                args = tc.get("input") if isinstance(tc.get("input"), dict) else {}
                spec = specs_by_name.get(name)
                if spec is None:
                    results.append({"id": tc_id, "content": f"ERROR: unknown tool {name}"})
                    continue

                if spec.ends_turn:
                    candidate_desc = f"{name}({json.dumps(args, ensure_ascii=False)})"
                    if not generate_recorded:
                        generate_recorded = True
                        ctx.trace.append({"stage": "generate", "draft": candidate_desc})

                    if refine_done < self.max_refine_iters:
                        if not ctx.can_invoke_subcall() or not ctx.can_continue_private():
                            ctx.trace.append(
                                {"stage": "refine_skipped", "iter": refine_done, "reason": "budget_before_feedback"}
                            )
                        else:
                            try:
                                fb = self._request_feedback(
                                    ctx,
                                    candidate_label=candidate_desc,
                                    iter_idx=refine_done,
                                    tool_summary="\n".join(tool_summaries[-6:]),
                                )
                            except ToolBudgetExceededError as exc:
                                ctx.trace.append({"stage": "refine_skipped", "iter": refine_done, "reason": str(exc)})
                                fb = None
                            if fb is not None:
                                ctx.trace.append(
                                    {"stage": "feedback", "iter": refine_done, "candidate": candidate_desc, **fb}
                                )
                                if fb["verdict"] == "REVISE":
                                    awaiting_refine = (refine_done, candidate_desc)
                                    refine_done += 1
                                    results.append(
                                        {
                                            "id": tc_id,
                                            "content": (
                                                "[SELF-REFINE FEEDBACK — action NOT sent yet]\n"
                                                f"Proposed: {candidate_desc}\n"
                                                f"Critique: {fb['critique']}\n"
                                                f"Suggestions: {json.dumps(fb['suggestions'], ensure_ascii=False)}\n"
                                                "You may run more workspace tools or submit a revised action."
                                            ),
                                        }
                                    )
                                    continue
                                refine_done += 1

                    receipt = ctx.execute_adapter_action(adapter, name, args)
                    tool_summaries.append(f"{name} -> {receipt.output[:300]}")
                    results.append({"id": tc_id, "content": receipt.output})
                    if receipt.ended_turn:
                        ctx.trace.append({"stage": "commit", "action": name, "args": args})
                        return ctx.build_decision(
                            method_name=self.name,
                            final_text=str(receipt.metadata.get("post_text") or receipt.output),
                            steps_taken=loop_step + 1,
                        )
                else:
                    receipt = ctx.execute_adapter_action(adapter, name, args)
                    tool_summaries.append(f"{name}({json.dumps(args, ensure_ascii=False)}) -> {receipt.output[:300]}")
                    results.append({"id": tc_id, "content": receipt.output})

            convo.append({"role": "tool_results", "results": results})
            loop_step += 1

        ctx.tracker.step_limit_fallback = True
        ctx.report_step(loop_step)
        close_out = ctx.call_closing(
            system=obs.system_prompt,
            messages=_append_user_instruction(convo, ctx.closing_prompt),
            stage="self_refine_closing",
        )
        closing_text = str(close_out.get("text") or "").strip()
        if closing_text:
            ctx.commit_text_action(adapter, closing_text)
        else:
            ctx.trace.append({"stage": "closing_failed", "reason": "empty_public_response"})
        return ctx.build_decision(method_name=self.name, final_text=closing_text, steps_taken=loop_step + 1)


__all__ = ["SelfRefineMethod"]
