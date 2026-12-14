"""CodeAct (Wang et al., ICML 2024) implemented as a scenario-agnostic TurnMethod (Route A).

Unifies reasoning and environment interaction via executable Python code blocks
in a stateful per-turn isolated Docker REPL with bridged host actions.
"""
from __future__ import annotations

from dataclasses import dataclass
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


def _build_codeact_system(base_system: str, obs_specs_text: str, *, has_tools: bool) -> str:
    end_hint = (
        "Call `send_message(text=...)` to post to the channel and end your turn, or `submit(note=...)` when ready to finish the task."
        if has_tools
        else "Call `post_message(text=...)` (or `final_answer(text=...)`) to post your one public message and end your turn."
    )
    addendum = (
        "CODEACT EXECUTION ENVIRONMENT (private per-turn Python REPL):\n"
        "You may inspect information, compute, and invoke environment actions by writing Python code inside a single "
        "```python ... ``` block. Variables and imports persist across steps within this turn only and are cleared "
        "after your turn ends. Only explicit calls to the environment action functions below affect the external task "
        "or channel.\n\n"
        f"Available pre-imported Python functions:\n{obs_specs_text}\n\n"
        f"{end_hint} Keep any reasoning outside the code block concise."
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
    version: str = "codeact_v1"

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

        def _action_handler(action_name: str, action_args: dict[str, Any]) -> dict[str, Any]:
            receipt = ctx.execute_adapter_action(adapter, action_name, action_args)
            return {
                "ok": receipt.ok,
                "ended_turn": receipt.ended_turn,
                "ended_episode": receipt.ended_episode,
                "output": receipt.output,
            }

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
                    break

                raw_text = str(out.get("text") or "")
                code = extract_python_code(raw_text)
                if not code:
                    clean = raw_text.strip()
                    if ctx.posts or ctx.ended_episode:
                        return ctx.build_decision(
                            method_name=self.name,
                            final_text=clean,
                            steps_taken=step_idx + 1,
                        )
                    if clean:
                        if not has_tools:
                            ctx.commit_text_action(adapter, clean)
                        ctx.trace.append({"stage": "plain_text_finish", "step": step_idx, "text": clean})
                        return ctx.build_decision(
                            method_name=self.name,
                            final_text=clean,
                            steps_taken=step_idx + 1,
                        )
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
                    break

                if session is None:
                    session = services.python_executor.open_session(
                        action_specs=obs.action_specs,
                        action_handler=_action_handler,
                    )

                exec_res = session.run_code(code)
                step_entry = {
                    "stage": "code_step",
                    "step": step_idx,
                    "code": code,
                    "ok": bool(exec_res.get("ok")),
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
                        "ok": step_entry["ok"],
                        "ended_turn": step_entry["ended_turn"],
                    },
                )

                if exec_res.get("ended_turn") or ctx.ended_episode:
                    return ctx.build_decision(
                        method_name=self.name,
                        final_text=ctx.posts[0] if ctx.posts else str(exec_res.get("stdout") or "").strip(),
                        steps_taken=step_idx + 1,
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

        # Reached step/budget limit without a turn-ending action: reserved plain-text closing.
        ctx.tracker.step_limit_fallback = True
        ctx.report_step(step_idx)
        close_prompt = (
            "No CodeAct execution steps remain. Post your final message now in plain text (no code blocks), "
            "following the original turn instructions."
        )
        close_msgs = [*convo, {"role": "user", "content": close_prompt}]
        close_out = ctx.call_closing(
            system=obs.system_prompt,
            messages=close_msgs,
            stage="codeact_closing",
        )
        closing_text = str(close_out.get("text") or "").strip()
        if closing_text:
            ctx.commit_text_action(adapter, closing_text)
        ctx.trace.append({"stage": "closing", "step": step_idx, "text": closing_text})
        return ctx.build_decision(method_name=self.name, final_text=closing_text, steps_taken=step_idx + 1)


__all__ = ["CodeActMethod"]
