"""Value of Information (VoI, ACL 2026 adapted) as a scenario-agnostic TurnMethod.

Supports two backends sharing the exact same belief/action elicitation and
decision execution pipeline:
- ``VoI-Text``: LLM estimates expected information value without Python.
- ``VoI-Exec``: LLM proposes priors, utilities, and observation likelihoods;
  isolated Docker Python computes exact Bayesian posteriors and net VoI:
      VoI(q) = E_{o}[max_a U(a | b, o)] - max_a U(a | b) - C(q).
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Literal

from socialrsi.agents.methods.base import (
    TurnExecutionContext,
    action_specs_to_tool_defs,
    emit_event,
    extract_json_object,
    format_visible_history,
    has_working_tools,
    uses_tool_mode,
)
from socialrsi.agents.registry import ToolBudgetExceededError
from socialrsi.agents.tool_loop import _append_user_instruction
from socialrsi.core.turn_protocol import (
    ScenarioTurnAdapter,
    TurnDecision,
    TurnMethod,
    TurnObservation,
    TurnRuntimeServices,
)

VoIBackend = Literal["text", "exec"]

VOI_ELICIT_SYSTEM = (
    "You are performing a Value of Information (VoI) decision analysis using ONLY visible information. "
    "Never invent hidden ground truth as observed fact. "
    "Formulate a compact decision model in JSON with keys:\n"
    '1. "hidden_states": list of {"id": str, "description": str, "prior": float} (2 to 4 mutually exclusive states).\n'
    '2. "direct_actions": list of {"id": str, "description": str, "utility_by_state": {state_id: float}} '
    "(utilities on roughly [0, 10] scale).\n"
    '3. "info_actions": list of {"id": str, "kind": "ask_teammate" or "inspect_tool", '
    '"question_or_tool": str, "cost": float, "outcomes": [{"id": str, "description": str, '
    '"likelihood_by_state": {state_id: float}}]}.\n'
    '4. "notes": short summary of key unknowns.\n'
    "Return ONLY valid JSON."
)

VOI_TEXT_EVAL_SYSTEM = (
    "You are evaluating candidate information-seeking actions vs direct decisions using Value of Information (VoI). "
    "Weigh expected decision improvement minus information-gathering cost and remaining rounds. "
    "Respond ONLY with JSON:\n"
    '{"selected_mode": "gather_info" or "act_directly", "selected_id": str, '
    '"expected_voi": float, "baseline_best_action": str, "rationale": str}.'
)

VOI_GROUNDED_ACT_TEMPLATE = (
    "PRIVATE VOI DECISION RECEIPT (computed solely from visible history — unverified hypothesis):\n"
    "{receipt_json}\n\n"
    "Use this decision guidance together with the original turn instructions. "
    "If selected_mode is \"gather_info\", focus on resolving the selected unknown cleanly without inventing facts; "
    "if \"act_directly\", proceed with the best grounded decision. "
    "Post your ONE final public channel message now in plain text."
)

VOI_TOOL_GUIDANCE_TEMPLATE = (
    "PRIVATE VOI DECISION RECEIPT (computed solely from visible history — unverified hypothesis):\n"
    "{receipt_json}\n\n"
    "Follow the original turn instructions and available tools. If selected_mode is \"gather_info\" and "
    "it targets a local inspection tool, perform that inspection first; if it targets asking a teammate, "
    "ask clearly via send_message; otherwise complete your work and call send_message or submit."
)


def build_voi_solver_script(
    model_spec: dict[str, Any],
    *,
    remaining_rounds: int,
    voi_threshold: float,
    has_local_tools: bool,
) -> str:
    """Build a deterministic self-contained Python script computing exact Bayes VoI."""
    payload_json = json.dumps(
        {
            "model": model_spec,
            "remaining_rounds": int(remaining_rounds),
            "voi_threshold": float(voi_threshold),
            "has_local_tools": bool(has_local_tools),
        },
        ensure_ascii=False,
    )
    return (
        "import json, math\n"
        f"CFG = json.loads({json.dumps(payload_json)})\n"
        """
def solve_voi(cfg):
    m = cfg["model"]
    states = [s for s in (m.get("hidden_states") or []) if isinstance(s, dict) and s.get("id")]
    actions = [a for a in (m.get("direct_actions") or []) if isinstance(a, dict) and a.get("id")]
    infos = [q for q in (m.get("info_actions") or []) if isinstance(q, dict) and q.get("id")]
    if not states or not actions:
        return {"ok": False, "error": "Missing hidden_states or direct_actions"}

    s_ids = [str(s["id"]) for s in states]
    raw_priors = [max(0.0, float(s.get("prior") or 0.0)) for s in states]
    p_sum = sum(raw_priors)
    if p_sum <= 0.0:
        priors = {sid: 1.0 / len(s_ids) for sid in s_ids}
    else:
        priors = {sid: p / p_sum for sid, p in zip(s_ids, raw_priors)}

    def expected_util(belief, action):
        umap = action.get("utility_by_state") or {}
        return sum(belief[sid] * float(umap.get(sid, 0.0)) for sid in s_ids)

    def best_action(belief):
        scored = [(expected_util(belief, a), str(a["id"])) for a in actions]
        scored.sort(key=lambda x: (-x[0], x[1]))
        return scored[0]

    def entropy(belief):
        return -sum(p * math.log2(p) for p in belief.values() if p > 1e-12)

    eu0, best_a0 = best_action(priors)
    h0 = entropy(priors)
    rem = int(cfg["remaining_rounds"])
    thresh = float(cfg["voi_threshold"])
    has_local = bool(cfg["has_local_tools"])

    candidates = []
    for q in infos:
        qid = str(q["id"])
        kind = str(q.get("kind") or "ask_teammate")
        cost = max(0.0, float(q.get("cost") or 0.0))
        outcomes = [o for o in (q.get("outcomes") or []) if isinstance(o, dict)]
        if not outcomes:
            continue
        # Normalize P(o | s, q) across outcomes for each state s.
        by_state_totals = {}
        for sid in s_ids:
            tot = sum(max(0.0, float((o.get("likelihood_by_state") or {}).get(sid, 0.0))) for o in outcomes)
            by_state_totals[sid] = tot
        post_eu = 0.0
        post_h = 0.0
        for o in outcomes:
            lmap = o.get("likelihood_by_state") or {}
            joint = {}
            for sid in s_ids:
                tot = by_state_totals[sid]
                lik = (max(0.0, float(lmap.get(sid, 0.0))) / tot) if tot > 0.0 else (1.0 / len(outcomes))
                joint[sid] = priors[sid] * lik
            p_o = sum(joint.values())
            if p_o <= 1e-12:
                continue
            post = {sid: joint[sid] / p_o for sid in s_ids}
            eu_o, _ = best_action(post)
            post_eu += p_o * eu_o
            post_h += p_o * entropy(post)
        evpi_gain = post_eu - eu0
        net_voi = evpi_gain - cost
        feasible = (rem > 0) or (kind == "inspect_tool" and has_local)
        candidates.append({
            "id": qid,
            "kind": kind,
            "question_or_tool": str(q.get("question_or_tool") or ""),
            "cost": round(cost, 6),
            "post_eu": round(post_eu, 6),
            "evpi_gain": round(evpi_gain, 6),
            "net_voi": round(net_voi, 6),
            "entropy_reduction": round(h0 - post_h, 6),
            "feasible": feasible,
        })

    feasible_cands = [c for c in candidates if c["feasible"] and c["net_voi"] > thresh]
    feasible_cands.sort(key=lambda c: (-c["net_voi"], -c["entropy_reduction"], c["id"]))
    if feasible_cands:
        chosen = feasible_cands[0]
        selected_mode = "gather_info"
        selected_id = chosen["id"]
    else:
        selected_mode = "act_directly"
        selected_id = best_a0

    return {
        "ok": True,
        "backend": "exec",
        "priors": {k: round(v, 6) for k, v in priors.items()},
        "baseline_eu": round(eu0, 6),
        "baseline_best_action": best_a0,
        "baseline_entropy": round(h0, 6),
        "candidates": candidates,
        "selected_mode": selected_mode,
        "selected_id": selected_id,
    }

print(json.dumps(solve_voi(CFG), ensure_ascii=False))
"""
    )


def _sanitized_elicit_model(raw: dict[str, Any], *, max_decision_actions: int, max_info_actions: int) -> dict[str, Any] | None:
    states = raw.get("hidden_states")
    actions = raw.get("direct_actions")
    infos = raw.get("info_actions")
    if not isinstance(states, list) or not isinstance(actions, list) or not states or not actions:
        return None
    return {
        "hidden_states": states[:4],
        "direct_actions": actions[: max(1, int(max_decision_actions))],
        "info_actions": (infos[: max(0, int(max_info_actions))] if isinstance(infos, list) else []),
        "notes": str(raw.get("notes") or "")[:400],
    }


@dataclass(frozen=True)
class VoIMethod(TurnMethod):
    """ACL 2026 Value of Information adapted for interactive collaboration (VoI-Text & VoI-Exec)."""

    backend: VoIBackend = "text"
    max_info_actions: int = 3
    max_decision_actions: int = 3
    voi_threshold: float = 0.0
    persist_beliefs: bool = False
    version: str = "voi_v1"

    def __post_init__(self) -> None:
        if self.backend not in ("text", "exec"):
            raise ValueError(f"Unsupported VoI backend: {self.backend!r}")

    @property
    def name(self) -> str:
        return f"voi_{self.backend}"

    def manifest(self) -> dict[str, Any]:
        return {
            "method": self.name,
            "version": self.version,
            "backend": self.backend,
            "max_info_actions": int(self.max_info_actions),
            "max_decision_actions": int(self.max_decision_actions),
            "voi_threshold": float(self.voi_threshold),
            "persist_beliefs": bool(self.persist_beliefs),
            "uses_python": self.backend == "exec",
            "cross_turn_memory": bool(self.persist_beliefs),
        }

    def run_turn(self, adapter: ScenarioTurnAdapter, services: TurnRuntimeServices) -> TurnDecision:
        if self.backend == "exec" and services.python_executor is None:
            raise RuntimeError("VoIMethod(backend='exec') requires TurnRuntimeServices.python_executor")

        obs = adapter.observe()
        ctx = TurnExecutionContext(obs=obs, services=services)
        has_tools = uses_tool_mode(obs.action_specs)

        # --- Stage 1: Elicit uncertainty & candidate info/decision actions (visible info only) ---
        ctx.report_step(0)
        elicit_spec: dict[str, Any] | None = None
        if ctx.can_continue_private():
            elicit_prompt = self._build_elicit_prompt(obs, services.episode_state)
            try:
                elicit_out = ctx.call_main(
                    system=VOI_ELICIT_SYSTEM,
                    messages=[{"role": "user", "content": elicit_prompt}],
                    tools=None,
                    stage="voi_elicit",
                    reserve_closing=True,
                )
                parsed = extract_json_object(str(elicit_out.get("text") or ""))
                if parsed is not None:
                    elicit_spec = _sanitized_elicit_model(
                        parsed,
                        max_decision_actions=self.max_decision_actions,
                        max_info_actions=self.max_info_actions,
                    )
                ctx.trace.append(
                    {
                        "stage": "elicit",
                        "ok": elicit_spec is not None,
                        "raw_text": str(elicit_out.get("text") or "")[:1500],
                    }
                )
            except ToolBudgetExceededError as exc:
                ctx.trace.append({"stage": "elicit", "ok": False, "fallback_reason": str(exc)})

        # --- Stage 2: Evaluate VoI (Text subcall OR Exec Python solver) ---
        ctx.report_step(1)
        voi_receipt: dict[str, Any]
        if elicit_spec is None:
            voi_receipt = {
                "ok": False,
                "backend": self.backend,
                "selected_mode": "act_directly",
                "selected_id": None,
                "fallback_reason": "elicit_unavailable_or_malformed",
            }
        elif self.backend == "exec":
            voi_receipt = self._evaluate_exec(ctx, obs, elicit_spec, has_tools=has_tools)
        else:
            voi_receipt = self._evaluate_text(ctx, obs, elicit_spec)

        ctx.trace.append({"stage": "voi_eval", **voi_receipt})
        emit_event(
            services,
            {
                "kind": "voi_eval",
                "round": obs.round_no,
                "backend": self.backend,
                "ok": bool(voi_receipt.get("ok")),
                "selected_mode": voi_receipt.get("selected_mode"),
                "selected_id": voi_receipt.get("selected_id"),
            },
        )

        if self.persist_beliefs and voi_receipt.get("ok"):
            # Store only sanitized visible belief summary in episode_state.
            services.episode_state["voi_beliefs"] = {
                "round_no": obs.round_no,
                "selected_mode": voi_receipt.get("selected_mode"),
                "selected_id": voi_receipt.get("selected_id"),
                "priors": voi_receipt.get("priors"),
            }

        # --- Stage 3: Grounded Execution ---
        if has_tools:
            return self._execute_tool_stage(adapter, ctx, voi_receipt)
        return self._execute_chat_stage(adapter, ctx, voi_receipt)

    def _build_elicit_prompt(self, obs: TurnObservation, episode_state: dict[str, Any]) -> str:
        parts = [
            f"Benchmark: {obs.benchmark} ({obs.environment_kind})",
            f"Seat: {obs.seat_name} ({obs.seat_role})",
            f"Round {obs.round_no} of {obs.max_rounds} (remaining rounds after this: {obs.remaining_rounds})",
            f"Submit currently available: {obs.submit_available}",
            f"Visible channel history:\n{format_visible_history(obs.visible_messages)}",
            f"Current turn prompt:\n{obs.turn_prompt}",
        ]
        if obs.visible_files:
            parts.append(f"Visible files: {', '.join(obs.visible_files[:40])}")
        if self.persist_beliefs and episode_state.get("voi_beliefs"):
            parts.append(f"Prior round sanitized VoI summary:\n{json.dumps(episode_state['voi_beliefs'], ensure_ascii=False)}")
        return "\n\n".join(parts)

    def _evaluate_text(
        self,
        ctx: TurnExecutionContext,
        obs: TurnObservation,
        elicit_spec: dict[str, Any],
    ) -> dict[str, Any]:
        if not ctx.can_invoke_subcall():
            return {
                "ok": False,
                "backend": "text",
                "selected_mode": "act_directly",
                "selected_id": None,
                "fallback_reason": "subcall_budget_exceeded",
            }
        eval_prompt = (
            f"Round {obs.round_no} of {obs.max_rounds} (remaining rounds after this: {obs.remaining_rounds}).\n"
            f"VoI threshold: {self.voi_threshold}.\n"
            f"Decision model:\n{json.dumps(elicit_spec, ensure_ascii=False)}"
        )
        try:
            out = ctx.call_submodel(
                sub_system=VOI_TEXT_EVAL_SYSTEM,
                sub_messages=[{"role": "user", "content": eval_prompt}],
                stage="voi_eval_text",
            )
        except ToolBudgetExceededError as exc:
            return {
                "ok": False,
                "backend": "text",
                "selected_mode": "act_directly",
                "selected_id": None,
                "fallback_reason": str(exc),
            }
        parsed = extract_json_object(str(out.get("text") or ""))
        if not parsed or parsed.get("selected_mode") not in ("gather_info", "act_directly"):
            return {
                "ok": False,
                "backend": "text",
                "selected_mode": "act_directly",
                "selected_id": None,
                "fallback_reason": "malformed_text_voi_json",
                "raw_text": str(out.get("text") or "")[:800],
            }
        mode = str(parsed["selected_mode"])
        if mode == "gather_info" and obs.remaining_rounds <= 0 and not has_working_tools(obs.action_specs):
            mode = "act_directly"
        return {
            "ok": True,
            "backend": "text",
            "selected_mode": mode,
            "selected_id": parsed.get("selected_id"),
            "expected_voi": parsed.get("expected_voi"),
            "baseline_best_action": parsed.get("baseline_best_action"),
            "rationale": str(parsed.get("rationale") or "")[:600],
        }

    def _evaluate_exec(
        self,
        ctx: TurnExecutionContext,
        obs: TurnObservation,
        elicit_spec: dict[str, Any],
        *,
        has_tools: bool,
    ) -> dict[str, Any]:
        assert ctx.services.python_executor is not None
        script = build_voi_solver_script(
            elicit_spec,
            remaining_rounds=obs.remaining_rounds,
            voi_threshold=self.voi_threshold,
            has_local_tools=has_tools,
        )
        try:
            res = ctx.services.python_executor.execute_oneshot(code=script)
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "backend": "exec",
                "selected_mode": "act_directly",
                "selected_id": None,
                "fallback_reason": f"python_executor_error:{type(exc).__name__}",
            }
        if not res.get("ok"):
            return {
                "ok": False,
                "backend": "exec",
                "selected_mode": "act_directly",
                "selected_id": None,
                "fallback_reason": "python_solver_failed",
                "stderr": str(res.get("stderr") or "")[:500],
            }
        parsed = extract_json_object(str(res.get("stdout") or ""))
        if not parsed or not parsed.get("ok"):
            return {
                "ok": False,
                "backend": "exec",
                "selected_mode": "act_directly",
                "selected_id": None,
                "fallback_reason": str((parsed or {}).get("error") or "solver_invalid_json"),
            }
        return parsed

    def _execute_chat_stage(
        self,
        adapter: ScenarioTurnAdapter,
        ctx: TurnExecutionContext,
        voi_receipt: dict[str, Any],
    ) -> TurnDecision:
        obs = ctx.obs
        ctx.report_step(2)
        receipt_json = json.dumps(voi_receipt, ensure_ascii=False)
        guidance = VOI_GROUNDED_ACT_TEMPLATE.format(receipt_json=receipt_json)
        convo = _append_user_instruction(obs.messages, guidance)
        out = ctx.call_closing(system=obs.system_prompt, messages=convo, stage="voi_act")
        text = str(out.get("text") or "").strip()
        ctx.commit_text_action(adapter, text)
        ctx.trace.append({"stage": "act", "text": text})
        return ctx.build_decision(method_name=self.name, final_text=text, steps_taken=3)

    def _execute_tool_stage(
        self,
        adapter: ScenarioTurnAdapter,
        ctx: TurnExecutionContext,
        voi_receipt: dict[str, Any],
    ) -> TurnDecision:
        obs = ctx.obs
        specs_by_name = {s.name: s for s in obs.action_specs}
        tool_defs = action_specs_to_tool_defs(obs.action_specs)
        receipt_json = json.dumps(voi_receipt, ensure_ascii=False)
        convo = _append_user_instruction(
            obs.messages,
            VOI_TOOL_GUIDANCE_TEMPLATE.format(receipt_json=receipt_json),
        )
        step_idx = 2
        while ctx.can_continue_private():
            ctx.report_step(step_idx)
            try:
                out = ctx.call_main(
                    system=obs.system_prompt,
                    messages=convo,
                    tools=tool_defs,
                    stage=f"voi_tool_step_{step_idx}",
                    reserve_closing=True,
                )
            except ToolBudgetExceededError:
                break
            calls = out.get("tool_calls") or []
            if not calls:
                text = str(out.get("text") or "").strip()
                ctx.trace.append({"stage": "tool_text_finish", "step": step_idx, "text": text})
                return ctx.build_decision(method_name=self.name, final_text=text, steps_taken=step_idx + 1)

            convo.append({"role": "assistant", "content": out.get("text", ""), "tool_calls": calls})
            results: list[dict[str, str]] = []
            for tc in calls:
                tc_id = str(tc["id"])
                name = str(tc["name"])
                args = tc.get("input") if isinstance(tc.get("input"), dict) else {}
                if name not in specs_by_name:
                    results.append({"id": tc_id, "content": f"ERROR: unknown tool {name}"})
                    continue
                receipt = ctx.execute_adapter_action(adapter, name, args)
                results.append({"id": tc_id, "content": receipt.output})
                if receipt.ended_turn:
                    ctx.trace.append({"stage": "tool_commit", "step": step_idx, "action": name})
                    return ctx.build_decision(
                        method_name=self.name,
                        final_text=str(receipt.metadata.get("post_text") or receipt.output),
                        steps_taken=step_idx + 1,
                    )
            convo.append({"role": "tool_results", "results": results})
            step_idx += 1

        ctx.tracker.step_limit_fallback = True
        ctx.report_step(step_idx)
        close_out = ctx.call_closing(
            system=obs.system_prompt,
            messages=_append_user_instruction(convo, ctx.closing_prompt),
            stage="voi_closing",
        )
        closing_text = str(close_out.get("text") or "").strip()
        if closing_text:
            ctx.commit_text_action(adapter, closing_text)
        return ctx.build_decision(method_name=self.name, final_text=closing_text, steps_taken=step_idx + 1)


__all__ = ["VoIBackend", "VoIMethod", "build_voi_solver_script"]
