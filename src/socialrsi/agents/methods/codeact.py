"""CodeAct (Wang et al., ICML 2024) implemented as a scenario-agnostic TurnMethod (Route A).

Unifies reasoning and environment interaction via executable Python code blocks
in a stateful per-turn isolated Docker REPL with bridged host actions.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from socialrsi.agents.methods.base import (
    TurnExecutionContext,
    emit_event,
    extract_python_code,
    format_action_specs_for_python,
    has_working_tools,
)
from socialrsi.agents.registry import ToolBudgetExceededError
from socialrsi.core.turn_protocol import (
    ScenarioTurnAdapter,
    TurnCodeSession,
    TurnDecision,
    TurnMethod,
    TurnRuntimeServices,
)

_SCRATCHPAD_PREFIX_RE = re.compile(
    r"(?im)^\s*(?:thought|reasoning|analysis|reflection|plan|scratchpad|action|observation)\s*:",
)


def _has_private_marker(text: str) -> bool:
    return bool(_SCRATCHPAD_PREFIX_RE.search(text) or re.search(
        r"</?(?:think|thinking|analysis|reasoning|scratchpad|execute)\b", text, re.IGNORECASE
    ))


def _looks_like_malformed_or_reasoning_leak(text: str) -> bool:
    """Detect unclosed code tags or explicit scratchpad reasoning that must never be posted publicly."""
    raw = str(text or "").strip()
    if not raw:
        return False
    if "```" in raw or "<execute" in raw.lower() or "</execute>" in raw.lower():
        return True
    if _has_private_marker(raw):
        return True
    return False


def _build_codeact_system(base_system: str, obs_specs_text: str, *, has_tools: bool) -> str:
    if has_tools:
        end_hint = (
            "Call `send_message(text=...)` to post to the channel and end your turn, "
            "or `submit(note=...)` when ready to finish the task. "
            "Do NOT output raw scratchpad reasoning without a ```python ... ``` block."
        )
    else:
        end_hint = (
            "Call `post_message(text=...)` (or `final_answer(text=...)`) inside ```python ... ``` to post your "
            "public message and end your turn. If no Python computation is needed, you may reply with ONLY the clean "
            "final public message (no Thought:/Reasoning: labels or code markers)."
        )
    addendum = (
        "CODEACT EXECUTION ENVIRONMENT (private per-turn Python REPL):\n"
        "You may inspect information, compute, and invoke environment actions by writing Python code inside a single "
        "```python ... ``` block. Variables and imports persist across steps within this turn only and are cleared "
        "after your turn ends. Only explicit calls to the environment action functions below affect the external task "
        "or channel.\n\n"
        f"Available pre-imported Python functions:\n{obs_specs_text}\n\n"
        f"{end_hint}"
    )
    return "\n\n".join(part for part in (base_system.rstrip(), addendum) if part)


def _format_exec_observation(res: dict[str, Any]) -> str:
    parts = [f"[Code Execution ok={bool(res.get('ok'))} timed_out={bool(res.get('timed_out'))}]"]
    stdout = str(res.get("stdout") or "").strip()
    stderr = str(res.get("stderr") or "").strip()
    if stdout:
        parts.append(f"STDOUT:\n{stdout}")
    if stderr:
        parts.append(f"STDERR:\n{stderr}")
    if not stdout and not stderr:
        parts.append("(no output)")
    parts.append(
        "Continue with another ```python ... ``` block, or call the turn-ending action function to finish your turn."
    )
    return "\n\n".join(parts)


@dataclass(frozen=True)
class CodeActMethod(TurnMethod):
    """ICML 2024 CodeAct via isolated per-turn Python REPL + ScenarioTurnAdapter bridge."""

    max_code_steps: int | None = None
    stateful_repl: bool = True
    version: str = "codeact_v2.1"

    @property
    def name(self) -> str:
        return "codeact"

    def manifest(self) -> dict[str, Any]:
        return {
            "method": self.name,
            "version": self.version,
            "route": "A_isolated_docker_repl_bridge",
            "max_code_steps": self.max_code_steps,
            "stateful_repl": bool(self.stateful_repl),
            "uses_python": True,
            "cross_turn_memory": False,
        }

    def run_turn(self, adapter: ScenarioTurnAdapter, services: TurnRuntimeServices) -> TurnDecision:
        if services.python_executor is None:
            raise RuntimeError("CodeActMethod requires TurnRuntimeServices.python_executor")

        obs = adapter.observe()
        ctx = TurnExecutionContext(obs=obs, services=services)
        has_tools = has_working_tools(obs.action_specs)
        specs_doc = format_action_specs_for_python(obs.action_specs)
        codeact_system = _build_codeact_system(obs.system_prompt, specs_doc, has_tools=has_tools)
        convo = [dict(m) for m in obs.messages]
        max_steps = (
            int(self.max_code_steps)
            if self.max_code_steps is not None
            else int(services.budget_policy.max_private_steps_per_turn)
        )

        session: TurnCodeSession | None = None
        code_steps = 0
        code_exec_failures = 0
        code_env_actions = 0
        code_final_action = False
        termination_kind = "budget_fallback"

        def _action_handler(action_name: str, action_args: dict[str, Any]) -> dict[str, Any]:
            nonlocal code_env_actions
            if action_name in {"post_message", "send_message", "submit", "final_answer"} and any(
                _has_private_marker(str(action_args.get(field) or ""))
                for field in ("text", "message", "note", "content")
            ):
                ctx.trace.append({"stage": "blocked_public_action", "name": action_name})
                return {"ok": False, "ended_turn": False, "ended_episode": False,
                        "output": "Private reasoning blocked. Send only the intended public message."}
            receipt = ctx.execute_adapter_action(adapter, action_name, action_args)
            if receipt.action.kind != "budget_blocked":
                code_env_actions += 1
            return {
                "ok": receipt.ok,
                "ended_turn": receipt.ended_turn,
                "ended_episode": receipt.ended_episode,
                "output": receipt.output,
            }

        def _finish(final_text: str, steps_taken: int, term_kind: str) -> TurnDecision:
            is_fallback = term_kind.endswith("_fallback")
            ctx.trace.append(
                {
                    "stage": "codeact_summary",
                    "termination_kind": term_kind,
                    "code_steps": code_steps,
                    "code_exec_failures": code_exec_failures,
                    "code_env_actions": code_env_actions,
                    "code_final_action": code_final_action,
                    "zero_code": code_steps == 0,
                    "plain_text_finish": term_kind in ("plain_text_finish", "code_then_plain_text"),
                    "fallback": is_fallback,
                }
            )
            return ctx.build_decision(method_name=self.name, final_text=final_text, steps_taken=steps_taken)

        step_idx = 0
        nudged = False
        try:
            while step_idx < max_steps and ctx.can_continue_private():
                ctx.report_step(step_idx)
                try:
                    out = ctx.call_main(
                        system=codeact_system,
                        messages=convo,
                        tools=None,
                        stage=f"codeact_step_{step_idx}",
                        reserve_closing=True,
                    )
                except ToolBudgetExceededError:
                    termination_kind = "budget_fallback"
                    break

                raw_text = str(out.get("text") or "")
                code = extract_python_code(raw_text)
                if not code:
                    clean = raw_text.strip()
                    if ctx.posts or ctx.ended_episode:
                        code_final_action = True
                        return _finish(clean, step_idx + 1, "code_final_action")

                    if _looks_like_malformed_or_reasoning_leak(raw_text):
                        if not nudged and ctx.can_continue_private():
                            nudged = True
                            convo.append({"role": "assistant", "content": raw_text})
                            convo.append(
                                {
                                    "role": "user",
                                    "content": (
                                        "Malformed code block or scratchpad text detected. Provide a complete "
                                        "```python ... ``` block (ending with post_message/send_message/submit) "
                                        "or ONLY your clean final public message."
                                    ),
                                }
                            )
                            step_idx += 1
                            continue
                        termination_kind = "format_error_fallback"
                        break

                    if clean:
                        if has_tools and code_steps == 0 and not nudged and ctx.can_continue_private():
                            nudged = True
                            convo.append({"role": "assistant", "content": raw_text})
                            convo.append(
                                {
                                    "role": "user",
                                    "content": "Emit a ```python ... ``` block to inspect files, run tools, and call send_message or submit.",
                                }
                            )
                            step_idx += 1
                            continue
                        if not has_tools:
                            ctx.commit_text_action(adapter, clean)
                        term_kind = "plain_text_finish" if code_steps == 0 else "code_then_plain_text"
                        ctx.trace.append({"stage": term_kind, "step": step_idx, "text": clean})
                        return _finish(clean, step_idx + 1, term_kind)

                    if not nudged and ctx.can_continue_private():
                        nudged = True
                        convo.append({"role": "assistant", "content": "(empty response)"})
                        convo.append(
                            {
                                "role": "user",
                                "content": "Emit a ```python ... ``` block that performs your computation or calls the turn-ending action.",
                            }
                        )
                        step_idx += 1
                        continue
                    termination_kind = "format_error_fallback"
                    break

                if session is None:
                    session = services.python_executor.open_session(
                        action_specs=obs.action_specs,
                        action_handler=_action_handler,
                    )

                code_steps += 1
                ctx.python_exec_calls += 1
                exec_res = session.run_code(code)
                exec_ok = bool(exec_res.get("ok"))
                if not exec_ok:
                    code_exec_failures += 1

                step_entry = {
                    "stage": "code_step",
                    "step": step_idx,
                    "code": code,
                    "ok": exec_ok,
                    "timed_out": bool(exec_res.get("timed_out")),
                    "sandbox_error": bool(exec_res.get("sandbox_error")),
                    "ended_turn": bool(exec_res.get("ended_turn")),
                    "ended_episode": bool(exec_res.get("ended_episode")),
                    "stdout": str(exec_res.get("stdout") or "")[:2000],
                    "stderr": str(exec_res.get("stderr") or "")[:1000],
                    "actions": [
                        {"name": a.get("name"), "ok": bool((a.get("receipt") or {}).get("ok"))}
                        for a in (exec_res.get("actions") or [])
                    ],
                }
                ctx.trace.append(step_entry)
                emit_event(
                    services,
                    {
                        "kind": "codeact_step",
                        "round": obs.round_no,
                        "step": step_idx,
                        "ok": exec_ok,
                        "ended_turn": step_entry["ended_turn"],
                    },
                )

                if exec_res.get("ended_turn") or ctx.ended_episode:
                    code_final_action = True
                    return _finish(
                        ctx.posts[0] if ctx.posts else "",
                        step_idx + 1,
                        "code_final_action",
                    )

                if not self.stateful_repl and session is not None:
                    session.close()
                    session = None

                convo.append({"role": "assistant", "content": raw_text})
                convo.append({"role": "user", "content": _format_exec_observation(exec_res)})
                step_idx += 1
        finally:
            if session is not None:
                session.close()

        # Reached step/budget limit or format/exec fallback without a turn-ending action.
        if termination_kind == "budget_fallback" and code_exec_failures > 0 and code_exec_failures == code_steps:
            termination_kind = "exec_failure_fallback"
        ctx.tracker.step_limit_fallback = True
        ctx.report_step(step_idx)
        close_prompt = (
            "No CodeAct execution steps remain. Post your final message now in plain text (no code blocks or "
            "reasoning prefixes), following the original turn instructions."
        )
        close_msgs = [*convo, {"role": "user", "content": close_prompt}]
        close_out = ctx.call_closing(
            system=obs.system_prompt,
            messages=close_msgs,
            stage="codeact_closing",
        )
        closing_text = str(close_out.get("text") or "").strip()
        if not closing_text or _looks_like_malformed_or_reasoning_leak(closing_text):
            reason = "malformed_public_response" if closing_text else "empty_public_response"
            ctx.trace.append({"stage": "closing_failed", "step": step_idx, "reason": reason})
            return _finish("", step_idx + 1, "invalid_closing_fallback")
        ctx.commit_text_action(adapter, closing_text)
        ctx.trace.append({"stage": "closing", "step": step_idx, "text": closing_text, "termination_kind": termination_kind})
        return _finish(closing_text, step_idx + 1, termination_kind)


__all__ = ["CodeActMethod"]
