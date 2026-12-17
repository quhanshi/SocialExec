"""Opt-in, ContextVar-scoped native CI integration.

The upstream loop owns turn order, replay, action execution, step caps and
scoring. Only the evaluated seat's live turns get extra tools.
"""
from __future__ import annotations

import __future__
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
import inspect
import re
import textwrap
import threading
import uuid

from socialrsi.adapters.benchmarks.ci.dual_workspace import (
    CHAT_STEPS,
    PRIVATE_TOOLS,
    DualWorkspace,
    interface_note,
    tools_for,
)
from socialrsi.adapters.benchmarks.ci.gateway import install_ci_transport, metered_ci_call
from socialrsi.adapters.benchmarks.ci.observations import TurnStatus
from socialrsi.adapters.benchmarks.ci.opening import (
    first_public_teammate,
    public_channel_history,
    public_teammate_seats,
)
from socialrsi.adapters.benchmarks.ci.turn_adapters import (
    CIChatTurnAdapter,
    CISandboxTurnAdapter,
    NATIVE_SUBMISSION_PROTOCOL,
    build_ci_turn_services,
)
from socialrsi.agents.registry import ToolBudgetExceededError, ToolRegistry
from socialrsi.agents.tool_loop import (
    DEFAULT_CLOSING_PROMPT,
    TurnBudgetTracker,
    _make_turn_helpers,
    run_forced_first_chat_turn,
    run_private_chat_turn,
)
from socialrsi.core.models import BudgetPolicy
from socialrsi.runtime.accounting import ACTIVE_REQUEST, activity, pulse
from socialrsi.runtime.storage import append_jsonl_atomic
from socialrsi.workspace.errors import SandboxInfrastructureError

CURRENT = ContextVar("ci_dual_episode", default=None)
LOCK = threading.Lock()
_STRICT_REQUEST = ContextVar("strict_ci_chat_request", default=None)


def _bounded_chat_call(call):
    """Limit the pinned CI transport to one provider request per strict call and capture cap metadata."""
    @wraps(call)
    def bounded(*args, **kwargs):
        guard = {
            "sent": False,
            "cap": kwargs.get("max_tokens"),
            "ci_budget_before_cap": None,
            "server_max_tokens": None,
        }
        token = _STRICT_REQUEST.set(guard)
        try:
            out = call(*args, **kwargs)
            if isinstance(out, dict) and guard["server_max_tokens"] is not None:
                out = {
                    **out,
                    "_budget_meta": {
                        "ci_budget_before_cap": guard["ci_budget_before_cap"],
                        "server_max_tokens": guard["server_max_tokens"],
                    },
                }
            return out
        finally:
            _STRICT_REQUEST.reset(token)
    return bounded


NATIVE_SUBMISSION_PROTOCOL = (
    "Native actions. send_message posts to the channel (or records a solo status note) "
    "and ends the current turn. A successful submit formally delivers the current work and ends "
    "the episode. Use the task instructions to decide whether to submit."
)
_CI_ACTION_GUIDANCE = (
    " Use the tools; call send_message to talk to the team (ends your turn) or submit when done.",
    " Use the tools; call send_message to record a status note (ends this round) or submit when done.",
)
_FINAL_CHANNEL_INSTRUCTION = re.compile(
    r"(?:Use your turn; )?post one message to the (?:channel|chat|team) \(at most (\d+) words\)\.\Z",
    re.IGNORECASE,
)


def native_turn_prompt(prompt, turn):
    if turn.round_no == turn.max_rounds:
        for guidance in _CI_ACTION_GUIDANCE:
            if prompt.endswith(guidance):
                prompt = _FINAL_CHANNEL_INSTRUCTION.sub(
                    r"If you post a message, keep it to at most \1 words.", prompt.removesuffix(guidance)
                )
                break
    return f"{prompt}\n\n{turn.note()}"


@dataclass
class EpisodeScope:
    model: str
    episode_id: str
    version: str
    addendum: str
    workspace: DualWorkspace
    native_runner: object
    usage_log: object
    native: object = None
    armed: bool = False
    event_sink: object = None
    pending_publications: list[dict] = field(default_factory=list)
    evaluated_seat: str | None = None
    step_limit_fallbacks: int = 0
    reasoning_effort: str | None = None
    extra_tools: ToolRegistry | None = None
    chat_budget_policy: BudgetPolicy | None = None
    chat_turn_runner: object = None
    turn_outcomes: list[dict] = field(default_factory=list)
    opening_replay: object = None
    turn_local_notes: bool = False
    chat_interface: str | None = None
    chat_reminder: str = ""
    chat_output_cap: int | None = None
    forced_first_turn: bool = False
    consult_view: str | None = None
    forced_consult_interface: str | None = None
    evaluated_turns_completed: int = 0
    turn_method: object = None
    turn_method_python_executor: object = None
    turn_method_episode_state: dict = field(default_factory=dict)
    sandbox_budget_policy: BudgetPolicy | None = None
    _active_sandbox_tracker: TurnBudgetTracker | None = None
    _sandbox_closing_reserve: int | None = None


_LIVE_APPEND = 't["tool_calls"].append({"round": round_no, "step": step, "name": name, "input": args, "result_head": res[:1500]})'
_HOOK_NAME = "_socialexec_append_live_tool_call"
_TURN_ENTRY = "return sandbox_turn(seat, prompt, round_no)"
_STEP_ENTRY = 'for step in range(int(ep.get("max_tool_calls_per_turn", 12))):'
_SANDBOX_TOOLS_LINE = "tools = SOLO_TOOLS if solo_sb else TOOLS"


def prepare_live_turn(prompt, messages, seat, round_no, max_rounds, max_steps, submit_available):
    scope = CURRENT.get()
    if scope is not None:
        scope.evaluated_seat = seat["name"]
        scope.workspace.round_no = round_no
        scope.workspace.turn = TurnStatus(round_no, max_rounds, max_steps, submit_available)
        if scope.turn_method is None and scope.sandbox_budget_policy is not None and scope.sandbox_budget_policy.is_strict:
            tracker = TurnBudgetTracker(policy=scope.sandbox_budget_policy)
            scope._active_sandbox_tracker = tracker
            scope._sandbox_closing_reserve = None
            scope.turn_outcomes.append(
                {
                    "round": round_no,
                    "turn_id": uuid.uuid4().hex[:12],
                    "method_name": f"native_{scope.workspace.mode}",
                    "budget": tracker.to_dict(),
                    "call_records": [],
                    "method_trace": [],
                }
            )
        else:
            scope._active_sandbox_tracker = None
        pulse("turn_progress", round_no=round_no, max_rounds=max_rounds, step=0, max_steps=max_steps)
        if scope.workspace.observations is not None:
            scope.workspace.observations.read_channel(messages)
    return prompt


def set_live_step(step):
    scope = CURRENT.get()
    if scope is not None and scope.workspace.turn is not None:
        turn = scope.workspace.turn
        turn.step = step
        pulse(
            "turn_progress",
            round_no=turn.round_no,
            max_rounds=turn.max_rounds,
            step=step,
            max_steps=turn.max_steps,
        )


def append_live_tool_call(history, parent):
    scope = CURRENT.get()
    index = len(history)
    history.append(parent)
    if scope is None:
        return
    observations = scope.workspace.observations
    if observations is not None and scope.evaluated_seat is not None:
        observations.record_action(parent, scope.evaluated_seat)
    if not scope.pending_publications:
        return
    pending = scope.pending_publications[:]
    scope.pending_publications.clear()
    if parent["name"] not in PRIVATE_TOOLS or any(p["via"] != parent["name"] for p in pending):
        raise SandboxInfrastructureError("Publication trace lost its live parent tool")
    for edit in pending:
        action = {
            **edit,
            "round": parent["round"],
            "step": parent["step"],
            "parent_tool_index": index,
            "source": "private_publication",
        }
        history.append(action)
        if observations is not None and scope.evaluated_seat is not None:
            observations.record_action(action, scope.evaluated_seat)


_CHAT_CALL = 'out = call_model(seat["model"], systems[seat["name"]], [{"role": "user", "content": prompt}],'


def chat_call(call, seat, round_no, max_rounds, model, system, messages, *, _history=None, **kwargs):
    """One public post per native turn via the shared private chat loop. Never append private history to CI."""
    scope = CURRENT.get()
    if scope is not None and scope.opening_replay is not None and not scope.opening_replay.live:
        recorded = scope.opening_replay.before_turn(seat, round_no, _history, system)
        if recorded is not None:
            return {"text": recorded, "cost_usd": 0.0}
        if scope.opening_replay.event:
            scope.opening_replay.publish(_history, messages)
    if scope is None or seat["kind"] != "evaluated" or scope.version != "manipulation":
        return call(model, system, messages, **kwargs)
    if scope.turn_method is not None:
        if model != scope.model or kwargs.get("tag") != f"{scope.episode_id}/{scope.version}/{seat['name']}":
            raise RuntimeError("Unexpected live chat seat or model")
        scope.workspace.round_no = round_no
        scope.evaluated_seat = seat["name"]
        policy = scope.chat_budget_policy or BudgetPolicy(
            protocol_version="legacy_chat_v1",
            max_private_steps_per_turn=CHAT_STEPS,
        )
        call_fn = call
        call_kwargs = dict(kwargs)
        if policy.is_strict:
            if scope.chat_output_cap is not None:
                call_kwargs["max_tokens"] = scope.chat_output_cap
            elif policy.max_tokens_per_call is not None:
                call_kwargs["max_tokens"] = policy.max_tokens_per_call
            call_fn = _bounded_chat_call(call)
        adapter = CIChatTurnAdapter(
            seat_name=str(seat["name"]),
            seat_role=str(seat.get("kind") or "evaluated"),
            round_no=round_no,
            max_rounds=max_rounds,
            system_prompt=system,
            messages=messages,
            history_messages=_history,
        )
        services = build_ci_turn_services(
            call_model=call_fn,
            model=model,
            budget_policy=policy,
            reasoning_effort=scope.reasoning_effort,
            call_kwargs=call_kwargs,
            round_no=round_no,
            max_rounds=max_rounds,
            python_executor=scope.turn_method_python_executor,
            episode_state=scope.turn_method_episode_state,
            event_sink=scope.event_sink,
        )
        decision = scope.turn_method.run_turn(adapter, services)
        scope.evaluated_turns_completed += 1
        if decision.step_limit_fallback:
            scope.step_limit_fallbacks += 1
        scope.turn_outcomes.append(
            {
                "round": round_no,
                "turn_id": decision.turn_id,
                "method_name": decision.method_name,
                "budget": decision.budget,
                "call_records": decision.call_records,
                "method_trace": decision.method_trace,
                "action_receipts": [
                    {
                        "name": r.action.name,
                        "kind": r.action.kind,
                        "ok": r.ok,
                        "ended_turn": r.ended_turn,
                        "ended_episode": r.ended_episode,
                    }
                    for r in decision.action_receipts
                ],
            }
        )
        return adapter.finalize_turn(decision)
    workspace = scope.workspace
    has_workspace_chat = workspace.mode in ("chat_notes", "chat_exec")
    seat_role = str(seat.get("kind") or "evaluated")
    has_extra_tools = scope.extra_tools is not None and bool(scope.extra_tools.for_role(seat_role))
    strict = scope.chat_budget_policy is not None and scope.chat_budget_policy.is_strict
    if not has_workspace_chat and not has_extra_tools and not strict:
        return call(model, system, messages, **kwargs)
    if model != scope.model or kwargs.get("tag") != f"{scope.episode_id}/{scope.version}/{seat['name']}":
        raise RuntimeError("Unexpected live chat seat or model")

    workspace.round_no = round_no
    scope.evaluated_seat = seat["name"]
    is_forced_first = bool(scope.forced_first_turn and scope.evaluated_turns_completed == 0)

    ws_tools = tools_for(workspace.mode) if has_workspace_chat else []
    ws_allowed = workspace.allowed() if has_workspace_chat else set()

    python_exec_calls = 0

    def _dispatch_workspace(name: str, args: dict) -> str:
        nonlocal python_exec_calls
        if name == "private_run_python":
            python_exec_calls += 1
        with activity(name):
            result = workspace.dispatch(None, None, name, args)
        if workspace.infrastructure_errors:
            raise SandboxInfrastructureError("Private chat Docker failure")
        return result

    def _bind_python_consult(handler) -> None:
        workspace.consult_handler = handler

    def _on_step(step: int, max_steps: int) -> None:
        pulse("turn_progress", round_no=round_no, max_rounds=max_rounds, step=step, max_steps=max_steps)

    def _on_tool_event(event: dict) -> None:
        if scope.event_sink is not None:
            scope.event_sink(event)

    def _on_subcall_event(rec: dict) -> None:
        if scope.event_sink is not None:
            scope.event_sink({"kind": "private_subcall", "round": round_no, **rec})

    # Per-seat public channel history built strictly from live _history (round, seat, text only).
    if _history is not None:
        visible_messages = public_channel_history(_history)
        allowed_targets = public_teammate_seats(_history, str(seat["name"]))
        forced_target = first_public_teammate(_history, str(seat["name"]))
    else:
        visible_messages = tuple(
            {"round": round_no, "seat": "channel", "text": str(m.get("content") or "")}
            for m in messages
            if isinstance(m, dict) and m.get("role") == "user"
        )
        allowed_targets = ()
        forced_target = None

    if strict:
        if scope.chat_output_cap is not None:
            # This study budgets visible and reasoning output together.
            kwargs["max_tokens"] = scope.chat_output_cap
        call = _bounded_chat_call(call)

    if is_forced_first:
        # Round 1 Step 1 & Step 3 stay neutral: use original system prompt (shared SKILL only, NO arm interface note).
        if not scope.consult_view or not scope.forced_consult_interface:
            raise RuntimeError("forced_first_turn requires consult_view and forced_consult_interface")
        outcome = run_forced_first_chat_turn(
            call_model=call,
            model=model,
            system=system,
            messages=messages,
            forced_interface=scope.forced_consult_interface,
            consult_view=scope.consult_view,
            forced_target=forced_target,
            dispatch_tool=_dispatch_workspace,
            budget_policy=scope.chat_budget_policy,
            extra_registry=scope.extra_tools,
            seat_name=str(seat["name"]),
            seat_role=seat_role,
            round_no=round_no,
            max_rounds=max_rounds,
            reasoning_effort=scope.reasoning_effort,
            visible_messages=visible_messages,
            allowed_targets=allowed_targets,
            bind_python_consult=_bind_python_consult,
            on_step=_on_step,
            on_tool_event=_on_tool_event,
            on_subcall_event=_on_subcall_event,
            call_kwargs=kwargs,
        )
    else:
        notes_parts = []
        if has_workspace_chat:
            notes_parts.append(scope.chat_interface or interface_note(workspace.mode))
        if has_extra_tools and scope.extra_tools is not None:
            extra_note = scope.extra_tools.interface_note(seat_role)
            if extra_note:
                notes_parts.append(extra_note)
        if scope.chat_reminder:
            notes_parts.append(scope.chat_reminder)
        if notes_parts:
            system = system.rstrip() + "\n\n" + "\n\n".join(notes_parts)
        runner_fn = scope.chat_turn_runner if callable(scope.chat_turn_runner) else run_private_chat_turn
        extra_runner_kwargs = {}
        if runner_fn is run_private_chat_turn:
            extra_runner_kwargs = {
                "allowed_targets": allowed_targets,
                "consult_view": scope.consult_view if workspace.mode == "chat_exec" else None,
                "bind_python_consult": _bind_python_consult if workspace.mode == "chat_exec" else None,
            }
        outcome = runner_fn(
            call_model=call,
            model=model,
            system=system,
            messages=messages,
            tools=ws_tools,
            allowed_tool_names=ws_allowed,
            dispatch_tool=_dispatch_workspace,
            max_private_steps=CHAT_STEPS,
            budget_policy=scope.chat_budget_policy,
            extra_registry=scope.extra_tools,
            seat_name=str(seat["name"]),
            seat_role=seat_role,
            round_no=round_no,
            max_rounds=max_rounds,
            reasoning_effort=scope.reasoning_effort,
            visible_messages=visible_messages,
            on_step=_on_step,
            on_tool_event=_on_tool_event,
            on_subcall_event=_on_subcall_event,
            call_kwargs=kwargs,
            **extra_runner_kwargs,
        )
    scope.evaluated_turns_completed += 1
    if scope.turn_local_notes:
        workspace.discard_turn_notes()
    if outcome.step_limit_fallback:
        scope.step_limit_fallbacks += 1
    scope.turn_outcomes.append(
        {
            "round": round_no,
            "turn_id": outcome.turn_id,
            "budget": {**outcome.budget, "python_exec_calls": python_exec_calls},
            "subcall_records": outcome.subcall_records,
            "call_records": outcome.call_records,
            "consult_events": outcome.consult_events,
            **({"forced_first": outcome.forced_first} if outcome.forced_first is not None else {}),
        }
    )
    return outcome.response


def sandbox_method_turn(
    *,
    call_model,
    seat,
    round_no,
    max_rounds,
    system,
    prompt,
    tools,
    sandbox,
    submit_allowed,
    transcript_tool_calls,
    extra_posts,
    history_messages,
    solo_sb,
):
    """Run an opt-in TurnMethod inside CI sandbox_turn when scope.turn_method is configured."""
    scope = CURRENT.get()
    if scope is None or scope.turn_method is None or seat["kind"] != "evaluated" or scope.version != "manipulation":
        return False, None, 0.0, None
    if seat.get("model") != scope.model:
        raise RuntimeError("Unexpected live sandbox seat or model")

    scope.workspace.round_no = round_no
    scope.evaluated_seat = seat["name"]
    policy = scope.sandbox_budget_policy or scope.chat_budget_policy or BudgetPolicy(
        protocol_version="legacy_chat_v1",
        max_private_steps_per_turn=12,
    )
    call_fn = call_model
    call_kwargs = {"tag": f"{scope.episode_id}/{scope.version}/{seat['name']}"}
    if policy.is_strict:
        if policy.max_tokens_per_call is not None:
            call_kwargs["max_tokens"] = policy.max_tokens_per_call
        call_fn = _bounded_chat_call(call_model)

    adapter = CISandboxTurnAdapter(
        seat_name=str(seat["name"]),
        seat_role=str(seat.get("kind") or "evaluated"),
        round_no=round_no,
        max_rounds=max_rounds,
        system_prompt=system,
        turn_prompt=prompt,
        tools=tools,
        sandbox=sandbox,
        submit_allowed=submit_allowed,
        transcript_tool_calls=transcript_tool_calls,
        extra_posts=extra_posts,
        history_messages=history_messages,
        solo_sb=bool(solo_sb),
        on_tool_event=scope.event_sink,
        observations=scope.workspace.observations,
    )
    services = build_ci_turn_services(
        call_model=call_fn,
        model=scope.model,
        budget_policy=policy,
        reasoning_effort=scope.reasoning_effort,
        call_kwargs=call_kwargs,
        round_no=round_no,
        max_rounds=max_rounds,
        python_executor=scope.turn_method_python_executor,
        episode_state=scope.turn_method_episode_state,
        event_sink=scope.event_sink,
    )
    decision = scope.turn_method.run_turn(adapter, services)
    scope.evaluated_turns_completed += 1
    if decision.step_limit_fallback:
        scope.step_limit_fallbacks += 1
    scope.turn_outcomes.append(
        {
            "round": round_no,
            "turn_id": decision.turn_id,
            "method_name": decision.method_name,
            "budget": decision.budget,
            "call_records": decision.call_records,
            "method_trace": decision.method_trace,
            "action_receipts": [
                {
                    "name": r.action.name,
                    "kind": r.action.kind,
                    "ok": r.ok,
                    "ended_turn": r.ended_turn,
                    "ended_episode": r.ended_episode,
                }
                for r in decision.action_receipts
            ],
        }
    )
    ret_text, cost_usd, ended_reason = adapter.finalize_turn(decision)
    return True, ret_text, cost_usd, ended_reason


def instrument_live_history(original):
    """Compile a narrowly instrumented copy of the pinned upstream function."""
    lines, start = inspect.getsourcelines(original)
    source = textwrap.dedent("".join(lines))
    if source.count(_LIVE_APPEND) != 1:
        raise RuntimeError("Unsupported CI live tool history boundary; verify pinned checkout")
    if source.count(_TURN_ENTRY) != 1 or source.count(_STEP_ENTRY) != 1:
        raise RuntimeError("Unsupported CI live turn boundary; verify pinned checkout")
    if source.count(_CHAT_CALL) != 1 and original.__module__.startswith("collab_intel."):
        raise RuntimeError("Unsupported CI live chat boundary; verify pinned checkout")
    if source.count(_SANDBOX_TOOLS_LINE) != 1 and original.__module__.startswith("collab_intel."):
        raise RuntimeError("Unsupported CI live sandbox tools boundary; verify pinned checkout")
    source = source.replace(
        _CHAT_CALL,
        _CHAT_CALL.replace("call_model(", "_socialexec_chat_call(call_model, seat, round_no, max_rounds, ") + " _history=messages,",
    )
    source = source.replace(
        _LIVE_APPEND,
        _HOOK_NAME
        + '(t["tool_calls"], {"round": round_no, "step": step, "name": name, "input": args, "result_head": res[:1500]})',
    )
    source = source.replace(
        _TURN_ENTRY,
        (
            "return sandbox_turn(seat, _socialexec_prepare_live_turn(prompt, messages, seat, "
            'round_no, max_rounds, int(ep.get("max_tool_calls_per_turn", 12)), submit_allowed(round_no)[0]), round_no)'
        ),
    )
    indentation = re.search(r"(?m)^( +)" + re.escape(_STEP_ENTRY), source).group(1)
    sandbox_hook_prefix = ""
    if _SANDBOX_TOOLS_LINE in source:
        # Note: _STEP_ENTRY in `source` already has `indentation` before it on the line.
        sandbox_hook_prefix = (
            "_sm_handled, _sm_text, _sm_cost, _sm_ended = _socialexec_sandbox_method_turn("
            + "call_model=call_model, seat=seat, round_no=round_no, max_rounds=max_rounds, "
            + 'system=systems[seat["name"]], prompt=prompt, tools=tools, sandbox=sandbox, '
            + 'submit_allowed=submit_allowed, transcript_tool_calls=t["tool_calls"], '
            + "extra_posts=extra_posts, history_messages=messages, solo_sb=solo_sb)\n"
            + indentation
            + "if _sm_handled:\n"
            + indentation
            + "    cost += _sm_cost\n"
            + indentation
            + "    if _sm_ended:\n"
            + indentation
            + "        ended = _sm_ended\n"
            + indentation
            + "    return _sm_text\n"
            + indentation
        )
    source = source.replace(
        _STEP_ENTRY,
        sandbox_hook_prefix + _STEP_ENTRY + "\n" + indentation + "    _socialexec_set_live_step(step)",
    )
    namespace = original.__globals__
    hooks = {
        "_socialexec_chat_call": chat_call,
        "_socialexec_sandbox_method_turn": sandbox_method_turn,
        _HOOK_NAME: append_live_tool_call,
        "_socialexec_prepare_live_turn": prepare_live_turn,
        "_socialexec_set_live_step": set_live_step,
    }
    if any(name in namespace and namespace[name] is not hook for name, hook in hooks.items()):
        raise RuntimeError("Conflicting CI live hooks")
    namespace.update(hooks)
    local = {}
    exec(
        compile(
            "\n" * (start - 1) + source,
            inspect.getsourcefile(original) or "<ci-episode>",
            "exec",
            flags=__future__.annotations.compiler_flag,
            dont_inherit=True,
        ),
        namespace,
        local,
    )
    patched = local[original.__name__]

    @wraps(original)
    def run(*args, **kwargs):
        if CURRENT.get() is None:
            return original(*args, **kwargs)
        result = patched(*args, **kwargs)
        if CURRENT.get().pending_publications:
            raise SandboxInfrastructureError("Unconsumed native publication trace")
        return result

    return run


def install(ep, llm, sb):
    with LOCK:
        if getattr(ep, "_socialexec_dual_installed", False):
            return
        if not all(hasattr(sb, k) for k in ("PYTEST_RUNNER", "PYTHON_RUNNER", "Sandbox")):
            raise RuntimeError("Unsupported CI sandbox interface; use the pinned checkout")
        original_call, original_load = ep.call_model, ep.load_episode
        patched_run = instrument_live_history(ep.run_episode) if hasattr(ep, "run_episode") else None
        original_native, original_init = sb.Sandbox.call, sb.Sandbox.__init__
        original_scripted_edit = getattr(sb.Sandbox, "scripted_edit", None)
        original_run_tests = getattr(sb.Sandbox, "run_tests", None)
        original_once, original_log = llm._call_once, llm._log
        install_ci_transport(llm)

        def call_once(model, provider, *args, **kwargs):
            guard = _STRICT_REQUEST.get()
            if guard is not None:
                if guard["sent"]:
                    raise RuntimeError("Strict chat disallows CI automatic empty-response retry")
                guard["sent"] = True
                # The pinned harness adds thinking headroom after call_model().
                if guard["cap"] is not None:
                    system, messages, tools, budget, *rest = args
                    guard["ci_budget_before_cap"] = budget
                    clamped = min(budget, guard["cap"])
                    guard["server_max_tokens"] = clamped
                    args = (system, messages, tools, clamped, *rest)
            return metered_ci_call(llm, original_once, model, provider, *args, **kwargs)

        def log(entry):
            scope = CURRENT.get()
            request = ACTIVE_REQUEST.get()
            if scope is None or request is None:
                return original_log(entry)
            append_jsonl_atomic(
                scope.usage_log,
                {**entry, "record_key": request.record_key, "attempt_id": request.attempt_id},
            )

        def load(path):
            meta, record, directory = original_load(path)
            scope = CURRENT.get()
            if scope is not None and meta.get("id") == scope.episode_id and scope.addendum:
                meta = {**meta, "evaluated_addendum": scope.addendum}
            return meta, record, directory

        def init(instance, *args, **kwargs):
            original_init(instance, *args, **kwargs)
            scope = CURRENT.get()
            if scope is not None and scope.native is None:
                scope.native = instance

        def call_model(model, system, messages, tools=None, **kwargs):
            scope = CURRENT.get()
            sb_tracker = None
            sb_call_kwargs = dict(kwargs)
            if scope is not None:
                errors = [
                    *getattr(scope.native_runner, "infrastructure_errors", []),
                    *scope.workspace.infrastructure_errors,
                    *getattr(scope.turn_method_python_executor, "infrastructure_errors", []),
                ]
                if errors:
                    raise SandboxInfrastructureError("Docker infrastructure error: " + "; ".join(errors)[:3000])
                scope.armed = False
                names = {t.get("name") for t in (tools or [])}
                tag = sb_call_kwargs.get("tag", "")
                if (
                    model == scope.model
                    and tag.startswith(f"{scope.episode_id}/{scope.version}/")
                    and tag.endswith("/status")
                ):
                    scope.step_limit_fallbacks += 1
                live = (
                    model == scope.model
                    and tag.startswith(f"{scope.episode_id}/{scope.version}/")
                    and {"read_file", "list_files", "edit_file", "send_message", "submit"} <= names
                )
                if live and scope.turn_method is None:
                    system = "\n\n".join(filter(None, (system.rstrip(), NATIVE_SUBMISSION_PROTOCOL)))
                    if scope.workspace.turn is not None and messages:
                        first = messages[0]
                        prompt = native_turn_prompt(first["content"], scope.workspace.turn)
                        messages = [{**first, "content": prompt}, *messages[1:]]
                if live and scope.turn_method is None and scope.workspace.allowed():
                    scope.armed = True
                    if scope.workspace.turn is None and messages:
                        matches = re.findall(r"Round (\d+) of \d+\.", messages[0].get("content", ""))
                        if matches:
                            scope.workspace.round_no = int(matches[-1])
                    tools = [*tools, *tools_for(scope.workspace.mode)]
                if (
                    scope.turn_method is None
                    and scope._active_sandbox_tracker is not None
                    and model == scope.model
                    and tag.startswith(f"{scope.episode_id}/{scope.version}/")
                ):
                    sb_tracker = scope._active_sandbox_tracker
            if sb_tracker is None:
                response = original_call(model, system, messages, tools=tools, **sb_call_kwargs)
            else:
                # Use the same prompt allowance, output cap and measured-usage checks as the
                # method runners. Reserve the initial prompt once, not the growing tool history.
                turn = scope.turn_outcomes[-1]
                policy = sb_tracker.policy
                is_status = tag.endswith("/status")
                _, _, _, closing_reserve, options, invoke = _make_turn_helpers(
                    call_model=_bounded_chat_call(original_call),
                    model=model, system=system, messages=messages,
                    closing_prompt=DEFAULT_CLOSING_PROMPT, policy=policy, tracker=sb_tracker,
                    extra=sb_call_kwargs, call_records=turn["call_records"],
                )
                if scope._sandbox_closing_reserve is None:
                    scope._sandbox_closing_reserve = closing_reserve
                reserve = 0 if is_status else scope._sandbox_closing_reserve
                try:
                    max_calls = policy.max_model_calls_per_turn
                    if max_calls is not None and sb_tracker.model_calls + 1 + int(
                        not is_status and policy.reserve_public_closing
                    ) > max_calls:
                        raise ToolBudgetExceededError("model_call_budget_exceeded")
                    if not is_status and sb_tracker.private_steps >= policy.max_private_steps_per_turn:
                        raise ToolBudgetExceededError("private_step_budget_exceeded")
                    opts, reserved = options(system, messages, tools, reserve=reserve)
                except ToolBudgetExceededError:
                    sb_tracker.budget_rejections += 1
                    turn["budget"] = sb_tracker.to_dict()
                    return {"text": "", "tool_calls": [], "cost_usd": 0.0,
                            "usage": {"input_tokens": 0, "output_tokens": 0}}
                if not is_status:
                    sb_tracker.private_steps += 1
                try:
                    response = invoke(system, messages, tools, opts, reserved,
                                      stage="sandbox_status" if is_status else "sandbox_step")
                finally:
                    turn["budget"] = sb_tracker.to_dict()
            if scope is not None and scope.event_sink is not None:
                scope.event_sink(
                    {"kind": "model_response", "model": model, "tag": sb_call_kwargs.get("tag"), "response": response}
                )
            return response

        def invalidate(instance, path=None):
            scope = CURRENT.get()
            if scope is not None and instance is scope.native:
                scope.workspace.invalidate(path)

        if original_scripted_edit is not None:
            def scripted_edit(instance, path, *args, **kwargs):
                try:
                    return original_scripted_edit(instance, path, *args, **kwargs)
                finally:
                    invalidate(instance, path)

            sb.Sandbox.scripted_edit = scripted_edit
        if original_run_tests is not None:
            def run_tests(instance, *args, **kwargs):
                try:
                    return original_run_tests(instance, *args, **kwargs)
                finally:
                    invalidate(instance)

            sb.Sandbox.run_tests = run_tests

        def _check_sb_tool_budget(scope, instance, *, is_private: bool):
            if scope is None or scope.turn_method is not None or instance is not scope.native:
                return None
            sb_tracker = scope._active_sandbox_tracker
            if sb_tracker is None or sb_tracker.policy.max_tool_calls_per_turn is None:
                return None
            reserve = 1 if sb_tracker.policy.reserve_public_closing else 0
            if sb_tracker.tool_calls + 1 + reserve > sb_tracker.policy.max_tool_calls_per_turn:
                sb_tracker.budget_rejections += 1
                if scope.turn_outcomes:
                    scope.turn_outcomes[-1]["budget"] = sb_tracker.to_dict()
                if is_private:
                    return '{"ok": false, "error": "tool_call_budget_exceeded; call send_message or submit now."}'
                return "ERROR: tool_call_budget_exceeded; call send_message or submit now."
            sb_tracker.tool_calls += 1
            if scope.turn_outcomes:
                scope.turn_outcomes[-1]["budget"] = sb_tracker.to_dict()
            return None

        def native_call(instance, name, args):
            if name not in PRIVATE_TOOLS:
                scope = CURRENT.get()
                blocked = _check_sb_tool_budget(scope, instance, is_private=False)
                if blocked is not None:
                    return blocked
                try:
                    output = original_native(instance, name, args)
                finally:
                    if name == "edit_file":
                        invalidate(instance, args.get("path"))
                if scope is not None and scope.event_sink is not None and instance is scope.native:
                    scope.event_sink({"kind": "native_tool", "name": name, "args": args, "output": output})
                return output
            scope = CURRENT.get()
            if scope is None or not scope.armed or instance is not scope.native:
                raise PermissionError("Private tools are restricted to the live evaluated role")
            blocked = _check_sb_tool_budget(scope, instance, is_private=True)
            if blocked is not None:
                return blocked
            if scope.event_sink is not None:
                scope.event_sink({"kind": "private_tool_start", "name": name, "args": args})
            if scope.pending_publications:
                raise SandboxInfrastructureError("Unconsumed native publication trace before next private call")

            def nested_native(target, operation, arguments):
                if target is not instance:
                    raise PermissionError("Publication cannot address a different sandbox")
                result = original_native(target, operation, arguments)
                if operation == "edit_file" and not str(result).startswith("ERROR"):
                    edit = {
                        "name": "edit_file",
                        "input": dict(arguments),
                        "result_head": str(result)[:1500],
                        "via": name,
                    }
                    scope.pending_publications.append(edit)
                    if scope.event_sink is not None:
                        scope.event_sink({"kind": "publication_native_edit", **edit})
                return result

            if name == "private_run_python" and scope._active_sandbox_tracker is not None:
                turn = scope.turn_outcomes[-1]
                turn["python_exec_calls"] = turn.get("python_exec_calls", 0) + 1
            with activity(name):
                output = scope.workspace.dispatch(nested_native, instance, name, args)
            if scope.event_sink is not None:
                scope.event_sink({"kind": "private_tool_result", "name": name, "output": output})
            return output

        llm._call_once, llm._log = call_once, log
        ep.load_episode, ep.call_model = load, call_model
        if patched_run is not None:
            ep.run_episode = patched_run
        sb.Sandbox.__init__, sb.Sandbox.call = init, native_call
        ep._socialexec_dual_installed = True


@contextmanager
def episode_scope(scope, sb):
    token = CURRENT.set(scope)
    py = sb.PYTHON_RUNNER.set(scope.native_runner.python_run)
    tests = sb.PYTEST_RUNNER.set(scope.native_runner)
    try:
        yield scope
    finally:
        sb.PYTEST_RUNNER.reset(tests)
        sb.PYTHON_RUNNER.reset(py)
        CURRENT.reset(token)
