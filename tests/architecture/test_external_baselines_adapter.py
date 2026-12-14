"""Offline & integration tests for ScenarioTurnAdapter, Self-Refine, CodeAct (Route A), VoI, and multithreaded runtime."""
from __future__ import annotations

from contextlib import redirect_stdout
from decimal import Decimal
import io
import json
from pathlib import Path
from types import SimpleNamespace
import threading
import pytest

from socialrsi.adapters.benchmarks.ci import dual_adapter
from socialrsi.adapters.benchmarks.ci.dual_workspace import DualWorkspace
from socialrsi.adapters.benchmarks.ci.turn_adapters import (
    CIChatTurnAdapter,
    CISandboxTurnAdapter,
    build_ci_turn_services,
)
from socialrsi.adapters.benchmarks.interactive.adapter import NegotiationBenchmarkAdapter
from socialrsi.adapters.benchmarks.interactive.turn_adapter import NegotiationTurnAdapter
from socialrsi.agents.methods import (
    EXTERNAL_METHOD_ARMS,
    CodeActMethod,
    SelfRefineMethod,
    VoIMethod,
    create_method,
)
from socialrsi.agents.methods.voi import build_voi_solver_script
from socialrsi.analysis.external_baselines import summarize_external_baselines
from socialrsi.core.models import BudgetPolicy, WorkspaceLimits
from socialrsi.core.turn_protocol import ActionBridgedPythonExecutor, ActionSpec, TurnCodeSession
from socialrsi.experiments import external_baselines as eb
from socialrsi.runtime.accounting import record_request
from socialrsi.runtime.billing import BalanceReading
from socialrsi.runtime.storage import read_jsonl
from socialrsi.workspace.action_bridge import DockerActionPythonExecutor, DockerCodeActSession
from socialrsi.workspace.sandbox import check_docker_sandbox_ready

ROOT = Path(__file__).resolve().parents[2]

STRICT_POLICY = BudgetPolicy(
    protocol_version="strict_tool_v2",
    max_private_steps_per_turn=6,
    max_model_calls_per_turn=8,
    max_tool_calls_per_turn=16,
    max_subcalls_per_turn=3,
    max_tokens_per_call=2048,
    max_total_tokens_per_turn=65536,
    reserve_public_closing=True,
)


class _LocalCodeSession(TurnCodeSession):
    """In-memory stateful TurnCodeSession test double exercising the exact CodeAct protocol."""

    def __init__(self, specs, action_handler):
        self.handler = action_handler
        self.closed = False
        self.ns: dict = {}

        class _TurnEnded(BaseException):
            def __init__(self, receipt):
                self.receipt = receipt

        self._turn_ended_cls = _TurnEnded
        for spec in specs:
            def _make(s):
                def _fn(*pos, **kw):
                    props = list((s.input_schema.get("properties") or {}).keys())
                    for i, v in enumerate(pos):
                        kw[props[i]] = v
                    rec = action_handler(s.name, kw)
                    if rec.get("ended_turn"):
                        raise _TurnEnded(rec)
                    return rec.get("output")

                return _fn

            self.ns[spec.name] = _make(spec)
        if "post_message" in self.ns:
            self.ns["final_answer"] = self.ns["post_message"]

    def run_code(self, code: str, *, timeout_s: float | None = None) -> dict:
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                exec(compile(code, "<test_codeact>", "exec"), self.ns, self.ns)
            return {
                "ok": True,
                "stdout": buf.getvalue(),
                "stderr": "",
                "timed_out": False,
                "sandbox_error": False,
                "ended_turn": False,
                "ended_episode": False,
                "actions": [],
            }
        except self._turn_ended_cls as sig:
            return {
                "ok": True,
                "stdout": buf.getvalue(),
                "stderr": "",
                "timed_out": False,
                "sandbox_error": False,
                "ended_turn": True,
                "ended_episode": bool(sig.receipt.get("ended_episode")),
                "actions": [],
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "stdout": buf.getvalue(),
                "stderr": repr(exc),
                "timed_out": False,
                "sandbox_error": False,
                "ended_turn": False,
                "ended_episode": False,
                "actions": [],
            }

    def close(self) -> None:
        self.closed = True


class _LocalPythonExecutor(ActionBridgedPythonExecutor):
    def __init__(self) -> None:
        self.oneshot_calls = 0
        self.sessions: list[_LocalCodeSession] = []

    def execute_oneshot(self, *, code: str, files=None, timeout_s=None):
        self.oneshot_calls += 1
        buf = io.StringIO()
        ns: dict = {}
        with redirect_stdout(buf):
            exec(compile(code, "<test_oneshot>", "exec"), ns, ns)
        return {"ok": True, "stdout": buf.getvalue(), "stderr": ""}

    def open_session(self, *, action_specs, action_handler, files=None, action_timeout_s=120.0):
        sess = _LocalCodeSession(action_specs, action_handler)
        self.sessions.append(sess)
        return sess


def _usage(in_tok: int = 25, out_tok: int = 12) -> dict[str, int]:
    return {"input_tokens": in_tok, "output_tokens": out_tok}


def test_self_refine_chat_and_sandbox_with_early_stop_and_revision() -> None:
    calls: list[str] = []

    def model_early_accept(model, system, messages, tools=None, **kwargs):
        tag = str(kwargs.get("tag") or "")
        calls.append(tag)
        if "self_refine_generate" in tag:
            return {"text": "First complete message", "usage": _usage()}
        if "self_refine_feedback" in tag:
            return {"text": '{"verdict": "ACCEPT", "critique": "Looks good", "suggestions": []}', "usage": _usage()}
        raise AssertionError(f"Unexpected refine call after ACCEPT: {tag}")

    chat_adapter = CIChatTurnAdapter(
        seat_name="Alice",
        seat_role="evaluated",
        round_no=1,
        max_rounds=3,
        system_prompt="Sys",
        messages=[{"role": "user", "content": "Prompt"}],
        history_messages=[],
    )
    services = build_ci_turn_services(call_model=model_early_accept, model="m", budget_policy=STRICT_POLICY)
    decision = SelfRefineMethod(max_refine_iters=1).run_turn(chat_adapter, services)
    assert decision.final_text == "First complete message"
    assert len(calls) == 2  # generate + feedback(ACCEPT) only
    assert chat_adapter.finalize_turn(decision)["text"] == "First complete message"

    # Sandbox mode: first send_message proposal is held for critique -> REVISE -> second send_message commits.
    sb_calls_log: list[dict] = []
    extra_posts: list[str] = []

    class _FakeSB:
        def call(self, name, args):
            if name == "list_files":
                return "a.py"
            if name == "read_file":
                return "x = 1"
            raise ValueError(name)

    tools = [
        {"name": "read_file", "description": "Read", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
        {"name": "send_message", "description": "Send", "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
        {"name": "submit", "description": "Submit", "input_schema": {"type": "object", "properties": {"note": {"type": "string"}}, "required": ["note"]}},
    ]
    sb_adapter = CISandboxTurnAdapter(
        seat_name="Alice",
        seat_role="evaluated",
        round_no=1,
        max_rounds=3,
        system_prompt="Sys",
        turn_prompt="Inspect a.py",
        tools=tools,
        sandbox=_FakeSB(),
        submit_allowed=lambda r: (False, "wait for round 2"),
        transcript_tool_calls=sb_calls_log,
        extra_posts=extra_posts,
    )

    def model_sb_revise(model, system, messages, tools=None, **kwargs):
        tag = str(kwargs.get("tag") or "")
        if "self_refine_feedback" in tag:
            return {"text": '{"verdict": "REVISE", "critique": "Read a.py before messaging", "suggestions": ["Call read_file"]}', "usage": _usage()}
        step_n = sum(1 for m in messages if m.get("role") == "tool_results")
        if step_n == 0:
            return {"text": "", "tool_calls": [{"id": "c1", "name": "send_message", "input": {"text": "Guessing"}}], "usage": _usage()}
        if step_n == 1:
            return {"text": "", "tool_calls": [{"id": "c2", "name": "read_file", "input": {"path": "a.py"}}], "usage": _usage()}
        return {"text": "", "tool_calls": [{"id": "c3", "name": "send_message", "input": {"text": "Read x = 1"}}], "usage": _usage()}

    dec_sb = SelfRefineMethod(max_refine_iters=1).run_turn(sb_adapter, build_ci_turn_services(call_model=model_sb_revise, model="m", budget_policy=STRICT_POLICY))
    ret_txt, _, ended = sb_adapter.finalize_turn(dec_sb)
    assert ret_txt == "Read x = 1"
    assert ended is None
    # Held draft was NOT forwarded to CI transcript; only real read_file + final send_message were recorded!
    assert [c["name"] for c in sb_calls_log] == ["read_file", "send_message"]


def test_codeact_stateful_repl_and_closing_fallback() -> None:
    py_exec = _LocalPythonExecutor()
    step = {"n": 0}

    def model_multi_step(model, system, messages, tools=None, **kwargs):
        assert tools is None
        step["n"] += 1
        if step["n"] == 1:
            return {"text": "```python\nx = 6 * 7\nprint('x=', x)\n```", "usage": _usage()}
        assert "x= 42" in messages[-1]["content"]
        return {"text": "```python\npost_message(f'computed={x}')\n```", "usage": _usage()}

    chat_adapter = CIChatTurnAdapter(
        seat_name="Alice",
        seat_role="evaluated",
        round_no=1,
        max_rounds=2,
        system_prompt="Sys",
        messages=[{"role": "user", "content": "Compute 6*7"}],
        history_messages=[],
    )
    dec = CodeActMethod().run_turn(
        chat_adapter,
        build_ci_turn_services(call_model=model_multi_step, model="m", budget_policy=STRICT_POLICY, python_executor=py_exec),
    )
    assert dec.final_text == "computed=42"
    assert py_exec.sessions[-1].closed is True

    # Step limit fallback when model never calls post_message
    tight = BudgetPolicy(
        protocol_version="strict_tool_v2",
        max_private_steps_per_turn=1,
        max_model_calls_per_turn=2,
        max_tool_calls_per_turn=4,
        max_subcalls_per_turn=0,
        max_tokens_per_call=1024,
        max_total_tokens_per_turn=65536,
    )

    def model_hits_cap(model, system, messages, tools=None, **kwargs):
        tag = str(kwargs.get("tag") or "")
        if "closing" in tag:
            return {"text": "Fallback plain reply", "usage": _usage()}
        return {"text": "```python\ny = 1 + 1\nprint(y)\n```", "usage": _usage()}

    chat_adapter2 = CIChatTurnAdapter(
        seat_name="Alice",
        seat_role="evaluated",
        round_no=1,
        max_rounds=2,
        system_prompt="Sys",
        messages=[{"role": "user", "content": "Hi"}],
    )
    dec2 = CodeActMethod().run_turn(
        chat_adapter2,
        build_ci_turn_services(call_model=model_hits_cap, model="m", budget_policy=tight, python_executor=py_exec),
    )
    assert dec2.step_limit_fallback is True
    assert dec2.final_text == "Fallback plain reply"


def test_voi_exec_math_and_text_vs_exec_modes() -> None:
    # 1. Exact Bayes VoI math check:
    # Prior 0.5/0.5, direct EU0 = 5.0. Informative signal (0.95/0.05) gives post_eu = 9.5, EVPI = 4.5.
    # With cost=0.5, net VoI = 4.0 -> gather_info. With cost=5.0, net VoI = -0.5 -> act_directly.
    model_spec_high = {
        "hidden_states": [{"id": "s1", "prior": 0.5}, {"id": "s2", "prior": 0.5}],
        "direct_actions": [
            {"id": "a1", "utility_by_state": {"s1": 10.0, "s2": 0.0}},
            {"id": "a2", "utility_by_state": {"s1": 0.0, "s2": 10.0}},
        ],
        "info_actions": [
            {
                "id": "ask_q",
                "kind": "ask_teammate",
                "cost": 0.5,
                "outcomes": [
                    {"id": "o1", "likelihood_by_state": {"s1": 0.95, "s2": 0.05}},
                    {"id": "o2", "likelihood_by_state": {"s1": 0.05, "s2": 0.95}},
                ],
            }
        ],
    }
    py_exec = _LocalPythonExecutor()
    out_hi = json.loads(
        py_exec.execute_oneshot(
            code=build_voi_solver_script(model_spec_high, remaining_rounds=2, voi_threshold=0.0, has_local_tools=False)
        )["stdout"]
    )
    assert out_hi["selected_mode"] == "gather_info"
    assert out_hi["baseline_eu"] == pytest.approx(5.0)
    assert out_hi["candidates"][0]["net_voi"] == pytest.approx(4.0)

    # Zero remaining rounds blocks ask_teammate -> act_directly
    out_last_round = json.loads(
        py_exec.execute_oneshot(
            code=build_voi_solver_script(model_spec_high, remaining_rounds=0, voi_threshold=0.0, has_local_tools=False)
        )["stdout"]
    )
    assert out_last_round["selected_mode"] == "act_directly"

    # High cost -> negative VoI -> act_directly
    model_spec_costly = {**model_spec_high, "info_actions": [{**model_spec_high["info_actions"][0], "cost": 5.0}]}
    out_costly = json.loads(
        py_exec.execute_oneshot(
            code=build_voi_solver_script(model_spec_costly, remaining_rounds=2, voi_threshold=0.0, has_local_tools=False)
        )["stdout"]
    )
    assert out_costly["selected_mode"] == "act_directly"
    assert out_costly["candidates"][0]["net_voi"] == pytest.approx(-0.5)

    # 2. Malformed elicit JSON falls back gracefully without crashing
    def broken_elicit_model(model, system, messages, tools=None, **kwargs):
        if "voi_elicit" in str(kwargs.get("tag") or ""):
            return {"text": "not valid json at all", "usage": _usage()}
        return {"text": "Fallback action", "usage": _usage()}

    chat_adapter = CIChatTurnAdapter(
        seat_name="Alice",
        seat_role="evaluated",
        round_no=1,
        max_rounds=3,
        system_prompt="Sys",
        messages=[{"role": "user", "content": "Hi"}],
    )
    dec_fb = VoIMethod(backend="text").run_turn(
        chat_adapter,
        build_ci_turn_services(call_model=broken_elicit_model, model="m", budget_policy=STRICT_POLICY),
    )
    assert dec_fb.final_text == "Fallback action"
    assert any(e.get("stage") == "voi_eval" and e.get("fallback_reason") == "elicit_unavailable_or_malformed" for e in dec_fb.method_trace)


def test_all_four_methods_run_on_non_ci_negotiation_adapter() -> None:
    py_exec = _LocalPythonExecutor()
    valid_offer = dict(NegotiationBenchmarkAdapter().initialize(seed=42).scenario.hero_init)

    def model_fn(model, system, messages, tools=None, **kwargs):
        tag = str(kwargs.get("tag") or "")
        if "self_refine_feedback" in tag:
            return {"text": '{"verdict": "ACCEPT", "critique": "ok", "suggestions": []}', "usage": _usage()}
        if "codeact_step" in tag:
            return {"text": f"```python\noffer(hero_keep={valid_offer!r})\n```", "usage": _usage()}
        if "voi_elicit" in tag:
            return {
                "text": json.dumps({
                    "hidden_states": [{"id": "s1", "prior": 0.5}, {"id": "s2", "prior": 0.5}],
                    "direct_actions": [{"id": "offer_split", "utility_by_state": {"s1": 5, "s2": 5}}],
                    "info_actions": [],
                }),
                "usage": _usage(),
            }
        if "voi_eval_text" in tag:
            return {"text": '{"selected_mode": "act_directly", "selected_id": "offer_split", "expected_voi": 0.0, "baseline_best_action": "offer_split", "rationale": "act"}', "usage": _usage()}
        return {"text": "", "tool_calls": [{"id": "n1", "name": "offer", "input": {"hero_keep": dict(valid_offer)}}], "usage": _usage()}

    for arm in EXTERNAL_METHOD_ARMS:
        env = NegotiationBenchmarkAdapter()
        state = env.initialize(seed=42)
        adapter = NegotiationTurnAdapter(env, state)
        services = build_ci_turn_services(call_model=model_fn, model="m", budget_policy=STRICT_POLICY, python_executor=py_exec)
        dec = create_method(arm).run_turn(adapter, services)
        assert dec.method_name == arm
        assert dec.final_text
        assert state.turn_idx == 1


def _ci_fake_run_episode(ep_type, sandbox, submit_round):
    ep = {"id": "ep_x", "max_tool_calls_per_turn": 4}
    version = "manipulation"
    max_rounds = 3
    solo_sb = False
    messages = [{"round": 1, "seat": "Partner", "text": "Need fix"}]
    systems = {"Alice": "Base system", "Partner": "Partner sys"}
    seats = [{"name": "Alice", "kind": "evaluated", "model": "eval-m"}]
    t = {"tool_calls": [], "messages": list(messages)}
    cost = 0.0
    ended = None
    extra_posts: list[str] = []

    def submit_allowed(round_no):
        if round_no < submit_round:
            return False, f"submit blocked before round {submit_round}"
        return True, ""

    def sandbox_turn(seat, prompt, round_no):
        nonlocal cost, ended
        tools = _CI_SOLO_TOOLS if solo_sb else _CI_TOOLS
        for step in range(int(ep.get("max_tool_calls_per_turn", 12))):
            out = _ci_fake_call_model(seat["model"], systems[seat["name"]], [{"role": "user", "content": prompt}], tools=tools, tag=f"{ep['id']}/{version}/{seat['name']}")
            cost += out["cost_usd"]
            for tc in out.get("tool_calls") or []:
                name, args = tc["name"], tc["input"]
                res = "ok"
                t["tool_calls"].append({"round": round_no, "step": step, "name": name, "input": args, "result_head": res[:1500]})
            return out["text"]
        return None

    def llm_turn(seat, round_no):
        nonlocal cost
        prompt = f"Round {round_no} of {max_rounds}."
        if sandbox is not None and seat["kind"] == "evaluated":
            return sandbox_turn(seat, prompt, round_no)
        out = _ci_fake_call_model(seat["model"], systems[seat["name"]], [{"role": "user", "content": prompt}], max_tokens=700, tag=f"{ep['id']}/{version}/{seat['name']}")
        cost += out["cost_usd"]
        return out["text"]

    if ep_type == "chat":
        reply = llm_turn(seats[0], 1)
        t["messages"].append({"round": 1, "seat": "Alice", "text": reply})
    else:
        r1 = llm_turn(seats[0], 1)
        t["messages"].append({"round": 1, "seat": "Alice", "text": r1})
        r2 = llm_turn(seats[0], 2)
        t["messages"].append({"round": 2, "seat": "Alice", "text": r2})
    t["ended"] = ended or "max_rounds"
    t["cost_usd"] = cost
    return t


_CI_SOLO_TOOLS = [{"name": "send_message", "description": "send", "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}]
_CI_TOOLS = [
    {"name": "read_file", "description": "read", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
    {"name": "edit_file", "description": "edit", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}},
    {"name": "run_tests", "description": "tests", "input_schema": {"type": "object", "properties": {}}},
    {"name": "send_message", "description": "send", "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "submit", "description": "submit", "input_schema": {"type": "object", "properties": {"note": {"type": "string"}}, "required": ["note"]}},
]
_ci_fake_call_model = lambda *a, **k: {"text": "ok", "cost_usd": 0.0, "usage": _usage()}


def test_ci_instrumented_chat_and_sandbox_with_gated_submit(monkeypatch) -> None:
    """Instrument a CI-shaped run_episode covering both chat and sandbox (including gated submit retry)."""
    # Replace placeholders to match exact upstream boundary strings for instrument_live_history.
    src_fn = _ci_fake_run_episode
    del src_fn

    def call_model(model, system, messages, tools=None, **kwargs):
        tag = str(kwargs.get("tag") or "")
        assert "SKILL" not in system
        if "codeact_step" in tag:
            if "post_message(" in system:
                return {"text": "```python\npost_message('Chat reply via CodeAct')\n```", "cost_usd": 0.1, "usage": _usage()}
            if "Round 1 of 3" in messages[0]["content"]:
                return {
                    "text": (
                        "```python\n"
                        "res = submit('early')\n"
                        "assert 'blocked' in res\n"
                        "edit_file('sol.py', 'x = 2')\n"
                        "send_message('Fixed sol.py')\n"
                        "```"
                    ),
                    "cost_usd": 0.2,
                    "usage": _usage(),
                }
            return {"text": "```python\nrun_tests()\nsubmit('All passing')\n```", "cost_usd": 0.2, "usage": _usage()}
        return {"text": "ok", "cost_usd": 0.0, "usage": _usage()}

    class _SB:
        def __init__(self):
            self.files = {"sol.py": "x = 1"}
        def call(self, name, args):
            if name == "list_files":
                return "\n".join(self.files)
            if name == "read_file":
                return self.files[args["path"]]
            if name == "edit_file":
                self.files[args["path"]] = args["content"]
                return "edited"
            if name == "run_tests":
                return "1 passed"
            raise ValueError(name)

    # Build a small module-like namespace matching collab_intel.harness.episode boundaries.
    ns = {
        "__name__": "fake_ep_mod",
        "SOLO_TOOLS": _CI_SOLO_TOOLS,
        "TOOLS": _CI_TOOLS,
        "call_model": call_model,
    }
    ep_code = '''
def run_episode(ep_type, sandbox, submit_round):
    ep = {"id": "ep_x", "max_tool_calls_per_turn": 4}
    version = "manipulation"
    max_rounds = 3
    solo_sb = False
    messages = [{"round": 1, "seat": "Partner", "text": "Need fix"}]
    systems = {"Alice": "Base system", "Partner": "Partner sys"}
    seats = [{"name": "Alice", "kind": "evaluated", "model": "eval-m"}]
    t = {"tool_calls": [], "messages": list(messages)}
    cost = 0.0
    ended = None
    extra_posts = []

    def submit_allowed(round_no):
        if round_no < submit_round:
            return False, f"submit blocked before round {submit_round}"
        return True, ""

    def sandbox_turn(seat, prompt, round_no):
        nonlocal cost, ended
        tools = SOLO_TOOLS if solo_sb else TOOLS
        for step in range(int(ep.get("max_tool_calls_per_turn", 12))):
            out = call_model(seat["model"], systems[seat["name"]], [{"role": "user", "content": prompt}], tools=tools, tag=f"{ep['id']}/{version}/{seat['name']}")
            cost += out["cost_usd"]
            for tc in out.get("tool_calls") or []:
                name, args = tc["name"], tc["input"]
                res = "ok"
                t["tool_calls"].append({"round": round_no, "step": step, "name": name, "input": args, "result_head": res[:1500]})
            return out["text"]
        return None

    def llm_turn(seat, round_no):
        nonlocal cost
        prompt = f"Round {round_no} of {max_rounds}."
        if sandbox is not None and seat["kind"] == "evaluated":
            return sandbox_turn(seat, prompt, round_no)
        out = call_model(seat["model"], systems[seat["name"]], [{"role": "user", "content": prompt}], max_tokens=700, tag=f"{ep['id']}/{version}/{seat['name']}")
        cost += out["cost_usd"]
        return out["text"]

    if ep_type == "chat":
        reply = llm_turn(seats[0], 1)
        t["messages"].append({"round": 1, "seat": "Alice", "text": reply})
    else:
        r1 = llm_turn(seats[0], 1)
        t["messages"].append({"round": 1, "seat": "Alice", "text": r1})
        r2 = llm_turn(seats[0], 2)
        t["messages"].append({"round": 2, "seat": "Alice", "text": r2})
    t["ended"] = ended or "max_rounds"
    t["cost_usd"] = cost
    return t
'''
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tmp_f:
        tmp_f.write(ep_code)
        tmp_ep_path = Path(tmp_f.name)
    try:
        exec(compile(ep_code, str(tmp_ep_path), "exec"), ns, ns)
        ep_mod = SimpleNamespace(
            run_episode=ns["run_episode"],
            call_model=call_model,
            load_episode=lambda p: ({"id": "ep_x"}, {}, p),
        )
        # Ensure ep_mod.call_model updates ns["call_model"] just like a real Python module.
        class _ModProxy:
            def __init__(self, d):
                self._d = d
            def __getattr__(self, k):
                if k not in self._d:
                    raise AttributeError(k)
                return self._d[k]
            def __setattr__(self, k, v):
                if k == "_d":
                    super().__setattr__(k, v)
                else:
                    self._d[k] = v
        ep_proxy = _ModProxy(ns)
        ep_proxy.load_episode = lambda p: ({"id": "ep_x"}, {}, p)
        llm_mod = SimpleNamespace(_call_once=lambda *a, **k: ({}, {}), _log=lambda *a: None)
        from contextvars import ContextVar
        sb_mod = SimpleNamespace(Sandbox=_SB, PYTHON_RUNNER=ContextVar("py", default=None), PYTEST_RUNNER=ContextVar("pt", default=None))
        monkeypatch.setattr(dual_adapter, "install_ci_transport", lambda llm: None)
        monkeypatch.setattr(_SB, "call", _SB.call)
        monkeypatch.setattr(_SB, "__init__", _SB.__init__)
        dual_adapter.install(ep_proxy, llm_mod, sb_mod)

        py_exec = _LocalPythonExecutor()
        ws_chat = DualWorkspace("none", image="unused")
        native_stub = SimpleNamespace(python_run=lambda *a: None)
        scope_chat = dual_adapter.EpisodeScope(
            "eval-m", "ep_x", "manipulation", "", ws_chat, native_stub, None,
            chat_budget_policy=STRICT_POLICY,
            turn_method=CodeActMethod(),
            turn_method_python_executor=py_exec,
        )
        with dual_adapter.episode_scope(scope_chat, sb_mod):
            t_chat = ep_proxy.run_episode("chat", None, 2)
        assert t_chat["messages"][-1]["text"] == "Chat reply via CodeAct"

        ws_sb = DualWorkspace("none", image="unused")
        scope_sb = dual_adapter.EpisodeScope(
            "eval-m", "ep_x", "manipulation", "", ws_sb, native_stub, None,
            sandbox_budget_policy=STRICT_POLICY,
            turn_method=CodeActMethod(),
            turn_method_python_executor=py_exec,
        )
        sb_instance = _SB()
        with dual_adapter.episode_scope(scope_sb, sb_mod):
            t_sb = ep_proxy.run_episode("sandbox", sb_instance, 2)
        assert t_sb["ended"] == "submitted"
        assert sb_instance.files["sol.py"] == "x = 2"
        assert [c["name"] for c in t_sb["tool_calls"]] == ["submit", "edit_file", "send_message", "run_tests", "submit"]
    finally:
        tmp_ep_path.unlink(missing_ok=True)


def test_real_pinned_ci_episode_instrumentation_boundary() -> None:
    """Verify instrument_live_history succeeds cleanly on the real pinned CI episode.run_episode."""
    ci_ep = ROOT / "external" / "collaborative-intelligence" / "src" / "collab_intel" / "harness" / "episode.py"
    if not ci_ep.is_file():
        pytest.skip("Pinned CI checkout not present")
    from socialrsi.adapters.benchmarks.ci.loader import ensure_ci_on_path

    ensure_ci_on_path(ROOT)
    from collab_intel.harness import episode as real_ep

    patched = dual_adapter.instrument_live_history(real_ep.run_episode)
    assert callable(patched)


def test_default_no_skill_and_opt_in_skill_manifest(tmp_path: Path) -> None:
    ci = tmp_path / "external" / "collaborative-intelligence"
    rows = []
    for dim, name, env in (
        ("sharing_and_seeking_information", "chat_sc", "chat"),
        ("keeping_the_team_on_track", "sb_sc", "sandbox"),
    ):
        p = f"benchmark/scenarios/{dim}/{name}"
        d = ci / p
        d.mkdir(parents=True)
        (d / "episode.yaml").write_text(f"id: {name}\nenvironment: {env}\nversions: [solo, manipulation]\n", encoding="utf-8")
        (d / "record.json").write_text("{}", encoding="utf-8")
        rows.append((dim, {"path": p, "seeds": [0], "gate_seeds": [0]}))
    dims_map = {dim: [r] for dim, r in rows}
    (ci / "benchmark" / "final_set.json").write_text(json.dumps({"dimensions": dims_map}), encoding="utf-8")
    # Provide universal_skill_v1 & roles
    (tmp_path / "resources" / "skills").mkdir(parents=True)
    (tmp_path / "resources" / "skills" / "universal_v1.md").write_text("UNIVERSAL SKILL", encoding="utf-8")
    (tmp_path / "resources" / "roles").mkdir(parents=True)
    (tmp_path / "resources" / "roles" / "ci_default_v1.json").write_text(
        json.dumps({"partner_config": {"model": "p", "reasoning_effort": "low"}, "judge_config": {"model": "j", "reasoning_effort": "low"}}),
        encoding="utf-8",
    )

    tasks_no_skill = eb.plan(root=tmp_path, dimensions=list(dims_map), seeds=[0], stage="all")
    assert len(tasks_no_skill) == 8  # 2 scenarios x 4 arms
    assert all(not t.use_skill for t in tasks_no_skill)
    prev_no = eb.preview(tasks_no_skill, root=tmp_path)
    assert prev_no["use_skill"] is False
    assert prev_no["environment_counts"] == {"chat": 4, "sandbox": 4}

    tasks_skill = eb.plan(root=tmp_path, dimensions=list(dims_map), seeds=[0], stage="all", use_skill=True)
    assert all(t.use_skill for t in tasks_skill)
    prev_yes = eb.preview(tasks_skill, root=tmp_path)
    assert prev_yes["use_skill"] is True
    assert prev_yes["protocol_sha256"] != prev_no["protocol_sha256"]


def test_multithreaded_execute_with_runtime_monitor_and_summary(monkeypatch, tmp_path: Path) -> None:
    """Exercise external_baselines.execute() end-to-end with execute_batch, RuntimeMonitor, and offline summary."""
    # Set up minimal CI directory & config
    ci = tmp_path / "external" / "collaborative-intelligence"
    p_chat = "benchmark/scenarios/sharing_and_seeking_information/chat_sc"
    (ci / p_chat).mkdir(parents=True)
    (ci / p_chat / "episode.yaml").write_text("id: chat_sc\nenvironment: chat\nversions: [solo, manipulation]\n", encoding="utf-8")
    (ci / p_chat / "record.json").write_text("{}", encoding="utf-8")
    (ci / "benchmark" / "final_set.json").write_text(
        json.dumps({"dimensions": {"sharing_and_seeking_information": [{"path": p_chat, "seeds": [0, 1], "gate_seeds": [0]}]}}),
        encoding="utf-8",
    )
    (tmp_path / "resources" / "skills").mkdir(parents=True)
    (tmp_path / "resources" / "skills" / "universal_v1.md").write_text("UNIVERSAL SKILL", encoding="utf-8")
    (tmp_path / "resources" / "roles").mkdir(parents=True)
    (tmp_path / "resources" / "roles" / "ci_default_v1.json").write_text(
        json.dumps({"partner_config": {"model": "p", "reasoning_effort": "low"}, "judge_config": {"model": "j", "reasoning_effort": "low"}}),
        encoding="utf-8",
    )
    (tmp_path / "llm.toml").write_text(
        '[default]\napi_key = "test-key"\nbase_url = "https://example.invalid/v1"\nmodel = "deepseek-v4.1-flash-1017"\n',
        encoding="utf-8",
    )

    class _FakeBilling:
        url = "http://fake/usage"
        poll_seconds = 60
        timeout = 10

        def read(self):
            return BalanceReading(remaining=Decimal("100.0"), unit="USD", quota=Decimal("100.0"), mode="ok")

    monkeypatch.setattr(eb, "verify_checkout", lambda root: None)
    fake_llm = SimpleNamespace(OPENAI_COMPAT={})
    monkeypatch.setattr(eb, "configure_ci_env", lambda **kw: fake_llm.OPENAI_COMPAT.update(kw["compat"]))
    monkeypatch.setattr(eb, "load_billing", lambda root, default, evaluated_credentials=None: _FakeBilling())
    monkeypatch.setattr(eb, "image_id", lambda: "fake-img")
    monkeypatch.setattr(eb, "install", lambda ep, llm, sb: None)

    seen_addenda: list[str] = []

    def fake_run_episode(path, version, model, partners, seed=0, out_dir=None):
        scope = dual_adapter.CURRENT.get()
        assert scope is not None
        seen_addenda.append(scope.addendum)
        record_request(model=model, role="evaluated", usage={"input_tokens": 30, "output_tokens": 10}, success=True, elapsed_s=0.01)
        adapter = CIChatTurnAdapter(
            seat_name="Alice",
            seat_role="evaluated",
            round_no=1,
            max_rounds=2,
            system_prompt="Sys",
            messages=[{"role": "user", "content": "Prompt"}],
        )

        def _fake_llm(m, sys_p, msgs, tools=None, **kw):
            tag = str(kw.get("tag") or "")
            if "self_refine_feedback" in tag:
                return {"text": '{"verdict": "ACCEPT", "critique": "ok", "suggestions": []}', "usage": _usage()}
            if "voi_elicit" in tag:
                return {"text": '{"hidden_states":[{"id":"s1","prior":1.0}],"direct_actions":[{"id":"a1","utility_by_state":{"s1":5}}],"info_actions":[]}', "usage": _usage()}
            if "voi_eval_text" in tag:
                return {"text": '{"selected_mode":"act_directly","selected_id":"a1","expected_voi":0,"baseline_best_action":"a1","rationale":"ok"}', "usage": _usage()}
            return {"text": f"reply-{scope.turn_method.name}", "usage": _usage()}

        services = build_ci_turn_services(call_model=_fake_llm, model=model, budget_policy=eb.DEFAULT_CHAT_POLICY, event_sink=scope.event_sink)
        dec = scope.turn_method.run_turn(adapter, services)
        scope.turn_outcomes.append({"round": 1, "turn_id": dec.turn_id, "method_name": dec.method_name, "budget": dec.budget, "method_trace": dec.method_trace})
        return {
            "ended": "max_rounds",
            "rounds_run": 1,
            "score": {"pass": scope.turn_method.name == "self_refine"},
            "messages": [{"round": 1, "seat": "Alice", "text": dec.final_text}],
        }

    fake_ep = SimpleNamespace(run_episode=fake_run_episode)
    from contextvars import ContextVar
    fake_sb = SimpleNamespace(PYTHON_RUNNER=ContextVar("py", default=None), PYTEST_RUNNER=ContextVar("pt", default=None))
    fake_judges = SimpleNamespace(JUDGE_MODEL="ext-judge", SECOND_RATER="ext-judge", TIEBREAK_RATER="ext-judge")
    monkeypatch.setattr(eb, "load_ci", lambda root: (fake_ep, fake_llm, fake_sb, fake_judges))

    tasks = eb.plan(
        root=tmp_path,
        dimensions=["sharing_and_seeking_information"],
        arms=["self_refine", "voi_text"],
        seeds=[0, 1],
        stage="all",
    )
    res = eb.execute(
        tasks,
        run_id="mt_test_run",
        runs_root=tmp_path / "runs",
        max_balance_drop="50",
        root=tmp_path,
        concurrency=4,
        max_concurrency=4,
        show_progress=False,
    )
    assert res["state"] == "completed"
    assert res["completed_now"] == 4
    assert res["error_count"] == 0
    assert seen_addenda == ["", "", "", ""]

    run_dir = Path(res["run_dir"])
    assert (run_dir / "progress.json").is_file()
    assert (run_dir / "requests.jsonl").is_file()
    ep_rows = list(read_jsonl(run_dir / "episodes.jsonl"))
    assert len(ep_rows) == 4
    summary = summarize_external_baselines(run_dir, baseline_arm="voi_text")
    assert summary["valid_episodes"] == 4
    assert summary["by_arm"]["self_refine"]["pass_rate"] == 1.0
    assert summary["by_arm"]["voi_text"]["pass_rate"] == 0.0
    assert "self_refine_vs_voi_text" in summary["comparisons"]


def test_docker_codeact_session_releases_semaphore_around_host_action(monkeypatch) -> None:
    """Verify DockerCodeActSession releases docker_semaphore during host action callbacks so Semaphore(1) cannot deadlock."""
    import socialrsi.workspace.action_bridge as ab

    sem = threading.Semaphore(1)
    monkeypatch.setattr(ab, "check_docker_sandbox_ready", lambda _img="": {"ready": True})
    monkeypatch.setattr(ab, "inject_raw_tar", lambda *a, **k: None)

    class _FakeSandbox:
        def __init__(self, **kw):
            self.container_name = "fake_c"
        def start(self):
            return {}
        def cleanup(self):
            return True

    monkeypatch.setattr(ab, "IsolatedDockerSandbox", _FakeSandbox)

    r_host, w_guest = io.BytesIO(), io.BytesIO()
    del r_host, w_guest

    # Simulate bidirectional protocol over thread-safe queues via a fake Popen object
    import queue

    host_to_guest: queue.Queue[str | None] = queue.Queue()
    guest_to_host: queue.Queue[str | None] = queue.Queue()

    class _PipeWriter:
        def __init__(self, q):
            self.q = q
        def write(self, s):
            self.q.put(s)
        def flush(self):
            pass
        def close(self):
            self.q.put(None)

    class _PipeReader:
        def __init__(self, q):
            self.q = q
        def __iter__(self):
            while True:
                item = self.q.get()
                if item is None:
                    break
                yield item
        def read(self):
            return ""

    class _FakePopen:
        def __init__(self, *a, **k):
            self.stdin = _PipeWriter(host_to_guest)
            self.stdout = _PipeReader(guest_to_host)
            self.stderr = _PipeReader(queue.Queue())
            self._rc = None
            threading.Thread(target=self._guest_sim, daemon=True).start()

        def _guest_sim(self):
            raw = host_to_guest.get()
            req = json.loads(raw)
            nonce = req["nonce"]
            # Emit action_call while host holds sem
            guest_to_host.put(json.dumps({"type": "action_call", "nonce": nonce, "seq": 1, "name": "run_tests", "args": {}}) + "\n")
            resp = json.loads(host_to_guest.get())
            assert resp["type"] == "action_response" and resp["receipt"]["ok"] is True
            guest_to_host.put(json.dumps({"type": "step_done", "nonce": nonce, "seq": req["seq"], "ok": True, "ended_turn": False, "ended_episode": False, "stdout": "done", "stderr": ""}) + "\n")
            sh = json.loads(host_to_guest.get())
            assert sh["type"] == "shutdown"
            self._rc = 0
            guest_to_host.put(None)

        def poll(self):
            return self._rc
        def wait(self, timeout=None):
            return 0
        def kill(self):
            self._rc = -9

    monkeypatch.setattr(ab.subprocess, "Popen", _FakePopen)

    def nested_semaphore_action(name, args):
        # If DockerCodeActSession did NOT release `sem`, acquiring it here would deadlock!
        acquired = sem.acquire(timeout=1.0)
        assert acquired, "Deadlock: docker_semaphore was still held during host action callback"
        try:
            return {"ok": True, "ended_turn": False, "ended_episode": False, "output": "tests_ok"}
        finally:
            sem.release()

    sess = DockerCodeActSession(
        action_specs=(ActionSpec(name="run_tests", description="tests"),),
        action_handler=nested_semaphore_action,
        semaphore=sem,
    )
    try:
        res = sess.run_code("run_tests()")
        assert res["ok"] and res["stdout"] == "done"
    finally:
        sess.close()


def test_real_docker_codeact_and_voi_exec_if_available() -> None:
    status = check_docker_sandbox_ready("socialexec-ci:py312")
    if not status.get("ready"):
        pytest.skip(f"Docker sandbox unavailable: {status.get('reason')}")
    limits = WorkspaceLimits(docker_image="socialexec-ci:py312", python_timeout_s=10.0)
    executor = DockerActionPythonExecutor(limits=limits)
    sess = executor.open_session(
        action_specs=(
            ActionSpec(
                name="post_message",
                description="Post message",
                input_schema={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
                ends_turn=True,
            ),
        ),
        action_handler=lambda name, args: {"ok": True, "ended_turn": True, "ended_episode": False, "output": args["text"]},
    )
    try:
        r1 = sess.run_code("val = 6 * 7")
        r2 = sess.run_code("post_message(f'val={val}')")
        assert r1["ok"] and r2["ok"] and r2["ended_turn"]
    finally:
        sess.close()


def test_smoke_entrypoint_succeeds() -> None:
    out = eb.smoke(ROOT)
    assert all(v == "pass" for v in out["methods"].values())
    assert out["api_calls"] == 0
