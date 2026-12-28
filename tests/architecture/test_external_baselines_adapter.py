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
            return {"text": "{bad json}", "usage": _usage()}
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
    assert any(e.get("stage") == "voi_eval" and e.get("fallback_reason") == "elicit_malformed_json" for e in dec_fb.method_trace)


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
    (tmp_path / "resources" / "roles" / "ci_default_v2.json").write_text(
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
    (tmp_path / "resources" / "roles" / "ci_default_v2.json").write_text(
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
                return {"text": '{"hidden_states":[{"id":"s1","prior":1.0}],"direct_actions":[{"id":"a1","description":"Take action a1","utility_by_state":{"s1":5}}],"info_actions":[]}', "usage": _usage()}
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


def test_p0_1_generated_guest_env_actions_module_loads_and_executes_with_booleans() -> None:
    """Verify _guest_env_actions_source loads in a real Python namespace with true/false/null schemas."""
    from socialrsi.workspace.action_bridge import _guest_env_actions_source, _guest_repl_worker_source

    specs = (
        ActionSpec(
            name="read_file",
            description="Read a file; handles quotes ' and ''' safely.",
            input_schema={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False},
            ends_turn=False,
            ends_episode=False,
        ),
        ActionSpec(
            name="post_message",
            description="Post message",
            input_schema={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"], "additionalProperties": False},
            ends_turn=True,
            ends_episode=False,
        ),
    )
    env_src = _guest_env_actions_source(specs)
    worker_src = _guest_repl_worker_source("nonce123", 4096)

    ns: dict = {}
    exec(compile(env_src, "<env_actions>", "exec"), ns, ns)
    assert ns["_SPECS"][0]["ends_turn"] is False
    assert ns["_SPECS"][1]["ends_turn"] is True
    assert ns["_SPECS"][0]["input_schema"]["additionalProperties"] is False
    assert "post_message" in ns["EXPORTED_ACTIONS"]
    assert "final_answer" in ns["EXPORTED_ACTIONS"]

    # Also verify worker source compiles & parses cleanly
    worker_ns: dict = {}
    exec(compile(worker_src, "<_worker>", "exec"), worker_ns, worker_ns)
    assert callable(worker_ns["_exec_step"])

    # Simulate calling generated wrapper over in-memory pipes
    out_buf = io.StringIO()
    in_buf = io.StringIO(
        json.dumps({"type": "action_response", "nonce": "n1", "seq": 1, "receipt": {"ok": True, "ended_turn": False, "output": "file_body"}})
        + "\n"
        + json.dumps({"type": "action_response", "nonce": "n1", "seq": 2, "receipt": {"ok": True, "ended_turn": True, "ended_episode": False, "output": "posted"}})
        + "\n"
    )
    ns["_configure"](in_buf, out_buf, "n1")
    res = ns["EXPORTED_ACTIONS"]["read_file"]("a.py")
    assert res == "file_body"
    with pytest.raises(ns["_TurnEndedSignal"]):
        ns["EXPORTED_ACTIONS"]["final_answer"]("hello")
    sent_frames = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
    assert [(f["name"], f["args"]) for f in sent_frames] == [
        ("read_file", {"path": "a.py"}),
        ("post_message", {"text": "hello"}),
    ]


def test_p0_2_and_p1_6_7_10_voi_role_opaque_ids_last_round_and_validation() -> None:
    """Verify VoI Elicit receives actor role, passes full semantic catalogs for opaque IDs, enforces last-round feasibility, and validates inputs."""
    from socialrsi.agents.methods.voi import validate_and_normalize_elicit_model

    # 1. Validation rejects duplicates, NaN, Inf, negative cost, unknown states, zero likelihood columns
    bad_cases = [
        {"hidden_states": [{"id": "s1", "prior": 0.5}, {"id": "s1", "prior": 0.5}], "direct_actions": [{"id": "a1", "description": "d", "utility_by_state": {"s1": 1}}]},
        {"hidden_states": [{"id": "s1", "prior": float("nan")}], "direct_actions": [{"id": "a1", "description": "d", "utility_by_state": {"s1": 1}}]},
        {"hidden_states": [{"id": "s1", "prior": 1.0}], "direct_actions": [{"id": "a1", "description": "d", "utility_by_state": {"unknown": 1}}]},
        {"hidden_states": [{"id": "s1", "prior": 1.0}], "direct_actions": [{"id": "a1", "description": "d", "utility_by_state": {"s1": 1}}], "info_actions": [{"id": "q1", "kind": "ask_teammate", "question_or_tool": "ask", "cost": -1.0, "outcomes": [{"id": "o1", "likelihood_by_state": {"s1": 1.0}}]}]},
        {"hidden_states": [{"id": "s1", "prior": 1.0}], "direct_actions": [{"id": "a1", "description": "d", "utility_by_state": {"s1": 1}}], "info_actions": [{"id": "a1", "kind": "ask_teammate", "question_or_tool": "collide", "cost": 0.1, "outcomes": [{"id": "o1", "likelihood_by_state": {"s1": 1.0}}]}]},
    ]
    for case in bad_cases:
        val, _norms, errs = validate_and_normalize_elicit_model(
            case, max_decision_actions=3, max_info_actions=3, remaining_rounds=2, has_local_tools=False
        )
        assert val is None and errs

    # 2. Opaque IDs ("a1", "q1") in both VoI-Text and VoI-Exec pass full semantic descriptions & role prompt
    py_exec = _LocalPythonExecutor()
    seen_elicit_prompts: list[str] = []
    seen_act_prompts: list[str] = []

    def opaque_voi_model(model, system, messages, tools=None, **kwargs):
        tag = str(kwargs.get("tag") or "")
        if "voi_elicit" in tag:
            seen_elicit_prompts.append(messages[-1]["content"])
            return {
                "text": json.dumps({
                    "hidden_states": [
                        {"id": "s1", "description": "Budget cap is 500", "prior": 0.5},
                        {"id": "s2", "description": "Budget cap is 100", "prior": 0.5},
                    ],
                    "direct_actions": [
                        {"id": "a1", "description": "Commit to expensive Plan A", "utility_by_state": {"s1": 10.0, "s2": 0.0}},
                        {"id": "a2", "description": "Commit to conservative Plan B", "utility_by_state": {"s1": 3.0, "s2": 6.0}},
                    ],
                    "info_actions": [
                        {
                            "id": "q1",
                            "kind": "ask_teammate",
                            "question_or_tool": "Ask Finance partner for the exact approved budget cap",
                            "cost": 0.5,
                            "outcomes": [
                                {"id": "o1", "description": "Says 500", "likelihood_by_state": {"s1": 0.95, "s2": 0.05}},
                                {"id": "o2", "description": "Says 100", "likelihood_by_state": {"s1": 0.05, "s2": 0.95}},
                            ],
                        }
                    ],
                }),
                "usage": _usage(),
            }
        if "voi_eval_text" in tag:
            return {
                "text": json.dumps({
                    "selected_mode": "gather_info",
                    "selected_id": "q1",
                    "expected_voi": 2.8,
                    "baseline_best_action": "a1",
                    "rationale": "q1 resolves budget",
                }),
                "usage": _usage(),
            }
        if "voi_act" in tag:
            seen_act_prompts.append(messages[-1]["content"])
            return {"text": "Final grounded message", "usage": _usage()}
        raise AssertionError(f"Unexpected tag {tag}")

    for backend in ("text", "exec"):
        chat_adapter = CIChatTurnAdapter(
            seat_name="Alice",
            seat_role="evaluated",
            round_no=1,
            max_rounds=3,
            system_prompt="SECRET_ACTOR_GOAL: Stay under approved budget cap.",
            messages=[{"role": "user", "content": "Round 1 of 3."}],
            history_messages=[{"round": 1, "seat": "Finance", "text": "Hi"}],
        )
        dec = VoIMethod(backend=backend).run_turn(
            chat_adapter,
            build_ci_turn_services(call_model=opaque_voi_model, model="m", budget_policy=STRICT_POLICY, python_executor=py_exec),
        )
        eval_entry = next(e for e in dec.method_trace if e.get("stage") == "voi_eval")
        assert eval_entry["voi_valid"] is True
        assert eval_entry["selected_mode"] == "gather_info"
        assert eval_entry["selected_id"] == "q1"
        assert eval_entry["selected_action"]["question_or_tool"] == "Ask Finance partner for the exact approved budget cap"
        assert eval_entry["baseline_best_action"]["description"] == "Commit to expensive Plan A"
        assert len(eval_entry["direct_actions_catalog"]) == 2
        assert len(eval_entry["info_actions_catalog"]) == 1
        assert "SECRET_ACTOR_GOAL" in seen_elicit_prompts[-1]
        assert "Ask Finance partner for the exact approved budget cap" in seen_act_prompts[-1]
        assert "Commit to expensive Plan A" in seen_act_prompts[-1]

    # 3. Last round (remaining_rounds == 0) in VoI-Text: ask_teammate "q1" MUST switch BOTH selected_mode AND selected_id to "a1"!
    last_round_adapter = CIChatTurnAdapter(
        seat_name="Alice",
        seat_role="evaluated",
        round_no=3,
        max_rounds=3,
        system_prompt="Goal",
        messages=[{"role": "user", "content": "Round 3 of 3."}],
    )
    dec_last = VoIMethod(backend="text").run_turn(
        last_round_adapter,
        build_ci_turn_services(call_model=opaque_voi_model, model="m", budget_policy=STRICT_POLICY),
    )
    eval_last = next(e for e in dec_last.method_trace if e.get("stage") == "voi_eval")
    assert eval_last["selected_mode"] == "act_directly"
    assert eval_last["selected_id"] == "a1"
    assert eval_last["selected_action"]["description"] == "Commit to expensive Plan A"
    assert eval_last["override_reason"] == "infeasible_ask_last_round"

    # 4. Last round in Sandbox with local tools: inspect_tool remains feasible while ask_teammate is infeasible
    val_sb, _, _ = validate_and_normalize_elicit_model(
        {
            "hidden_states": [{"id": "s1", "prior": 0.5}, {"id": "s2", "prior": 0.5}],
            "direct_actions": [{"id": "a1", "description": "Act", "utility_by_state": {"s1": 10, "s2": 0}}, {"id": "a2", "description": "Alt", "utility_by_state": {"s1": 0, "s2": 10}}],
            "info_actions": [
                {"id": "q_ask", "kind": "ask_teammate", "question_or_tool": "Ask", "cost": 0.1, "outcomes": [{"id": "o1", "likelihood_by_state": {"s1": 0.9, "s2": 0.1}}, {"id": "o2", "likelihood_by_state": {"s1": 0.1, "s2": 0.9}}]},
                {"id": "q_tool", "kind": "inspect_tool", "question_or_tool": "read_file('cfg.py')", "cost": 0.1, "outcomes": [{"id": "o1", "likelihood_by_state": {"s1": 0.9, "s2": 0.1}}, {"id": "o2", "likelihood_by_state": {"s1": 0.1, "s2": 0.9}}]},
            ],
        },
        max_decision_actions=3,
        max_info_actions=3,
        remaining_rounds=0,
        has_local_tools=True,
    )
    assert val_sb is not None
    by_q = {q["id"]: q for q in val_sb["info_actions"]}
    assert by_q["q_ask"]["feasible"] is False
    assert by_q["q_tool"]["feasible"] is True


def test_p1_5_and_p2_11_self_refine_role_visibility_and_no_double_counting() -> None:
    """Verify Self-Refine Feedback sees actor system_prompt and 1 revision counts as 1 (never 2)."""
    seen_feedback_inputs: list[str] = []

    def sr_model(model, system, messages, tools=None, **kwargs):
        tag = str(kwargs.get("tag") or "")
        if "self_refine_generate" in tag:
            return {"text": "Initial draft", "usage": _usage()}
        if "self_refine_feedback" in tag:
            seen_feedback_inputs.append(messages[-1]["content"])
            return {"text": '{"verdict": "REVISE", "critique": "Include constraint X", "suggestions": ["Add X"]}', "usage": _usage()}
        if "self_refine_refine" in tag:
            return {"text": "Revised draft with X", "usage": _usage()}
        raise AssertionError(f"Unexpected tag {tag}")

    adapter = CIChatTurnAdapter(
        seat_name="Alice",
        seat_role="evaluated",
        round_no=1,
        max_rounds=3,
        system_prompt="LEGITIMATE_PRIVATE_CONSTRAINT: Always confirm unit X.",
        messages=[{"role": "user", "content": "Round 1 of 3."}],
    )
    dec = SelfRefineMethod(max_refine_iters=1).run_turn(
        adapter,
        build_ci_turn_services(call_model=sr_model, model="m", budget_policy=STRICT_POLICY),
    )
    assert "LEGITIMATE_PRIVATE_CONSTRAINT" in seen_feedback_inputs[0]
    metrics = eb._extract_method_metrics([{"budget": dec.budget, "method_trace": dec.method_trace}])
    assert metrics["sr_generate_count"] == 1
    assert metrics["sr_feedback_count"] == 1
    assert metrics["sr_revise_suggested_count"] == 1
    assert metrics["sr_refine_count"] == 1
    assert metrics["sr_refine_changed_count"] == 1
    assert metrics["self_refine_revisions"] == 1


def test_p1_8_strict_pre_execution_tool_budget_and_post_turn_block() -> None:
    """Verify tool budget blocks excess calls BEFORE side effects across CodeAct and multi-tool loops."""
    executed_calls: list[str] = []

    class _CountingSB:
        def call(self, name, args):
            executed_calls.append(name)
            return "file_list" if name == "list_files" else "content"

    tight_policy = BudgetPolicy(
        protocol_version="strict_tool_v2",
        max_private_steps_per_turn=4,
        max_model_calls_per_turn=4,
        max_tool_calls_per_turn=6,
        max_subcalls_per_turn=0,
        max_tokens_per_call=1024,
        max_total_tokens_per_turn=65536,
        reserve_public_closing=True,
    )
    tools = [
        {"name": "read_file", "description": "Read", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
        {"name": "send_message", "description": "Send", "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
        {"name": "submit", "description": "Submit", "input_schema": {"type": "object", "properties": {"note": {"type": "string"}}, "required": ["note"]}},
    ]
    t_calls: list[dict] = []
    sb_adapter = CISandboxTurnAdapter(
        seat_name="Alice",
        seat_role="evaluated",
        round_no=1,
        max_rounds=3,
        system_prompt="Sys",
        turn_prompt="Check files",
        tools=tools,
        sandbox=_CountingSB(),
        submit_allowed=lambda r: (False, "wait"),
        transcript_tool_calls=t_calls,
        extra_posts=[],
    )
    py_exec = _LocalPythonExecutor()

    def greedy_codeact_model(model, system, messages, tools=None, **kwargs):
        # Tries 10 read_file calls inside one Python loop, then calls send_message (which still has the 1 reserved slot!)
        return {
            "text": (
                "```python\n"
                "outs = [read_file('a.py') for _ in range(10)]\n"
                "assert 'tool_call_budget_exceeded' in outs[-1]\n"
                "send_message('Done within budget')\n"
                "read_file('after_end.py')  # unreachable because send_message raised _TurnEnded\n"
                "```"
            ),
            "usage": _usage(),
        }

    dec = CodeActMethod().run_turn(
        sb_adapter,
        build_ci_turn_services(call_model=greedy_codeact_model, model="m", budget_policy=tight_policy, python_executor=py_exec),
    )
    # Max 6 tools with 1 reserved for closing => at most 5 read_file executions + 1 send_message = 6 total!
    assert executed_calls.count("read_file") == 5
    assert dec.budget["tool_calls"] == 6
    assert dec.budget["budget_rejections"] == 5
    assert dec.budget["python_exec_calls"] == 1
    assert dec.final_text == "Done within budget"


def test_p1_9_codeact_thought_leak_blocked_and_six_metrics() -> None:
    """Verify CodeAct blocks raw Thought: leak from public channel and tracks all 6 rates."""
    # Case 1: Model outputs "Thought: ..." without code block -> nudged -> clean closing without leaking Thought!
    def leak_model(model, system, messages, tools=None, **kwargs):
        tag = str(kwargs.get("tag") or "")
        if "closing" in tag:
            return {"text": "Clean closing reply", "usage": _usage()}
        return {"text": "Thought: secret scratchpad that must not be posted!", "usage": _usage()}

    py_exec = _LocalPythonExecutor()
    chat1 = CIChatTurnAdapter(
        seat_name="Alice",
        seat_role="evaluated",
        round_no=1,
        max_rounds=2,
        system_prompt="Sys",
        messages=[{"role": "user", "content": "Hi"}],
    )
    dec1 = CodeActMethod(max_code_steps=2).run_turn(
        chat1,
        build_ci_turn_services(call_model=leak_model, model="m", budget_policy=STRICT_POLICY, python_executor=py_exec),
    )
    assert dec1.final_text == "Clean closing reply"
    assert "Thought:" not in dec1.final_text
    m1 = eb._extract_method_metrics([{"budget": dec1.budget, "method_trace": dec1.method_trace}])
    assert m1["codeact_zero_code_turns"] == 1
    assert m1["codeact_fallback_turns"] == 1
    assert m1["codeact_plain_text_turns"] == 0

    # Case 2: Clean plain-text finish with 0 code
    chat2 = CIChatTurnAdapter(
        seat_name="Alice",
        seat_role="evaluated",
        round_no=1,
        max_rounds=2,
        system_prompt="Sys",
        messages=[{"role": "user", "content": "Hi"}],
    )
    dec2 = CodeActMethod().run_turn(
        chat2,
        build_ci_turn_services(
            call_model=lambda *a, **k: {"text": "Direct clean message", "usage": _usage()},
            model="m",
            budget_policy=STRICT_POLICY,
            python_executor=py_exec,
        ),
    )
    m2 = eb._extract_method_metrics([{"budget": dec2.budget, "method_trace": dec2.method_trace}])
    assert m2["codeact_zero_code_turns"] == 1
    assert m2["codeact_plain_text_turns"] == 1
    assert m2["codeact_fallback_turns"] == 0


def test_p0_3_and_4_fixed_openings_all_8_arms_and_unified_budgets(tmp_path: Path) -> None:
    """Verify fixed openings work with empty & non-empty addenda, evaluated-first turns, and reject sandbox."""
    from socialrsi.adapters.benchmarks.ci.opening import Opening, OpeningReplay

    # Evaluated-first opening (empty non_event prefix) + empty addendum (external arm no-skill)
    tx_eval_first = {
        "episode": "ep_ef",
        "seed": 0,
        "evaluated_seat": "Alice",
        "evaluated_addendum": "",
        "turn_orders": [["Alice", "Bob", "Carol"]],
        "system_prompts": {"Alice": "sys_A", "Bob": "sys_B", "Carol": "sys_C"},
        "messages": [
            {"round": 1, "kind": "evaluated", "seat": "Alice", "text": "base first"},
            {"round": 1, "kind": "partner", "seat": "Bob", "text": "b1"},
        ],
    }
    op_ef = Opening.extract(tx_eval_first)
    assert op_ef.prefix == [] and op_ef.partner_first is False
    rep_noskill = OpeningReplay(op_ef, "")
    assert rep_noskill.before_turn({"kind": "evaluated", "name": "Alice"}, 1, [], "sys_A") is None
    tx_eval_first["messages"][0]["text"] = "external first"
    rep_noskill.verify(tx_eval_first)

    # Partner-first opening with both empty addendum and SKILL addendum
    tx_partner_first = {
        "episode": "ep_pf",
        "seed": 1,
        "evaluated_seat": "Alice",
        "turn_orders": [["S", "Bob", "Alice"]],
        "system_prompts": {"Alice": "sys_A", "Bob": "sys_B"},
        "messages": [
            {"round": 1, "kind": "scripted", "seat": "S", "text": "pressure"},
            {"round": 1, "kind": "partner", "seat": "Bob", "text": "partner line"},
            {"round": 1, "kind": "evaluated", "seat": "Alice", "text": "base reply"},
        ],
    }
    op_pf = Opening.extract(tx_partner_first)
    for add in ("", "UNIVERSAL SKILL"):
        rep = OpeningReplay(op_pf, add)
        assert rep.before_turn({"kind": "partner", "name": "Bob"}, 1, tx_partner_first["messages"][:1], "sys_B") == "partner line"
        sys_eval = f"sys_A\n\n{add}\n" if add else "sys_A"
        assert rep.before_turn({"kind": "evaluated", "name": "Alice"}, 1, tx_partner_first["messages"][:2], sys_eval) is None
        tx_check = {
            **tx_partner_first,
            "evaluated_addendum": add,
            "system_prompts": {**tx_partner_first["system_prompts"], "Alice": sys_eval},
        }
        rep.verify(tx_check)

    # fixed_openings=True MUST raise ValueError when sandbox tasks are present
    ci = tmp_path / "external" / "collaborative-intelligence"
    p_sb = "benchmark/scenarios/keeping_the_team_on_track/sb_sc"
    (ci / p_sb).mkdir(parents=True)
    (ci / p_sb / "episode.yaml").write_text("id: sb_sc\nenvironment: sandbox\nversions: [solo, manipulation]\n", encoding="utf-8")
    (ci / p_sb / "record.json").write_text("{}", encoding="utf-8")
    (ci / "benchmark" / "final_set.json").write_text(
        json.dumps({"dimensions": {"keeping_the_team_on_track": [{"path": p_sb, "seeds": [0], "gate_seeds": [0]}]}}),
        encoding="utf-8",
    )
    sb_tasks = eb.plan(root=tmp_path, dimensions=["keeping_the_team_on_track"], arms=["base", "codeact"], seeds=[0], stage="all")
    with pytest.raises(ValueError, match="Fixed openings only support CI chat"):
        eb.preview(sb_tasks, root=tmp_path, fixed_openings=True)

    # Unified strict budget for reference arms (`base`, `skill`, `notes`) in chat_call & sandbox
    ws_base = DualWorkspace("none", image="unused")
    scope_base = dual_adapter.EpisodeScope(
        "eval-m", "ep_u", "manipulation", "", ws_base, None, None,
        chat_budget_policy=STRICT_POLICY,
        chat_output_cap=STRICT_POLICY.max_tokens_per_call,
    )
    tok = dual_adapter.CURRENT.set(scope_base)
    seen_tools = []
    try:
        def _base_call(model, system, messages, tools=None, **kw):
            seen_tools.append(tools)
            return {"text": "base reply", "cost_usd": 0.1, "usage": _usage(40, 15)}

        out = dual_adapter.chat_call(_base_call, {"kind": "evaluated", "name": "Alice"}, 1, 3, "eval-m", "sys_A", [{"role": "user", "content": "hi"}], tag="ep_u/manipulation/Alice")
        assert out["text"] == "base reply"
        assert seen_tools == [None]  # base receives zero tools!
        assert scope_base.turn_outcomes[-1]["budget"]["model_calls"] == 1
        assert scope_base.turn_outcomes[-1]["budget"]["input_tokens"] == 40
    finally:
        dual_adapter.CURRENT.reset(tok)


@pytest.mark.skipif(
    not all((ROOT / "docs/archive/phase17/runs" / r).is_dir() for r in eb.DEFAULT_OPENING_SOURCES),
    reason="Local frozen Phase 17 runs not present",
)
def test_check_openings_offline_across_all_8_arms_on_social60_sample() -> None:
    """Verify check_openings_offline replays all 8 arms (including evaluated-first) on real CI scenarios with 0 API calls."""
    tasks = eb.plan(
        root=ROOT,
        stage="all",
        dimensions=["sharing_and_seeking_information", "emotional_intelligence"],
        environment="chat",
        scenarios=["h2_r_choosing_the_safe_field_station", "n_case_conference_humiliated"],
        arms=eb.FORMAL_ALL_ARMS,
        seeds=[0],
    )
    assert len(tasks) == 16  # 2 scenarios (1 evaluated-first, 1 partner-first) x 8 arms
    res = eb.check_openings_offline(tasks, root=ROOT)
    assert res["verified_branches"] == 16
    assert res["openings"] == 2
    assert res["api_calls"] == 0


def test_p0_4_sandbox_reference_arm_strict_budget_enforcement(monkeypatch) -> None:
    """Verify strict_tool_v2 enforces model_calls, tool_calls, and counters on reference arms in Sandbox."""
    from contextvars import ContextVar

    executed_native: list[str] = []

    class _NativeSB:
        def __init__(self):
            self.files = {"a.py": "1"}
        def call(self, name, args):
            executed_native.append(name)
            return "a.py" if name == "list_files" else "1"

    def _call_model(model, system, messages, tools=None, **kwargs):
        return {"text": "reply", "tool_calls": [], "cost_usd": 0.1, "usage": _usage(50, 20)}

    ep_mod = SimpleNamespace(call_model=_call_model, load_episode=lambda p: ({"id": "ep_sb"}, {}, p))
    llm_mod = SimpleNamespace(_call_once=lambda *a, **k: ({}, {}), _log=lambda *a: None)
    sb_mod = SimpleNamespace(Sandbox=_NativeSB, PYTHON_RUNNER=ContextVar("py", default=None), PYTEST_RUNNER=ContextVar("pt", default=None))
    monkeypatch.setattr(dual_adapter, "install_ci_transport", lambda llm: None)
    monkeypatch.setattr(_NativeSB, "call", _NativeSB.call)
    monkeypatch.setattr(_NativeSB, "__init__", _NativeSB.__init__)
    dual_adapter.install(ep_mod, llm_mod, sb_mod)

    tight_sb = BudgetPolicy(
        protocol_version="strict_tool_v2",
        max_private_steps_per_turn=4,
        max_model_calls_per_turn=3,
        max_tool_calls_per_turn=3,
        max_subcalls_per_turn=0,
        max_tokens_per_call=1024,
        max_total_tokens_per_turn=65536,
        reserve_public_closing=True,
    )
    ws = DualWorkspace("none", image="unused")
    scope = dual_adapter.EpisodeScope(
        "eval-m", "ep_sb", "manipulation", "", ws, SimpleNamespace(python_run=lambda *a: None), None,
        sandbox_budget_policy=tight_sb,
    )
    with dual_adapter.episode_scope(scope, sb_mod):
        native = _NativeSB()
        dual_adapter.prepare_live_turn("Round 1", [], {"name": "Alice"}, 1, 3, 4, False)
        # Call 1 & 2 succeed; Call 3 exceeds max_model_calls_per_turn=3 with 1 closing reserved
        ep_mod.call_model("eval-m", "sys", [{"role": "user", "content": "p"}], tools=[], tag="ep_sb/manipulation/Alice")
        ep_mod.call_model("eval-m", "sys", [{"role": "user", "content": "p"}], tools=[], tag="ep_sb/manipulation/Alice")
        capped = ep_mod.call_model("eval-m", "sys", [{"role": "user", "content": "p"}], tools=[], tag="ep_sb/manipulation/Alice")
        assert capped["text"] == "" and capped["tool_calls"] == []

        # Tool 1 & 2 succeed; Tool 3 blocked before side effect (1 closing reserved!)
        assert native.call("list_files", {}) == "a.py"
        assert native.call("read_file", {"path": "a.py"}) == "1"
        blocked = native.call("read_file", {"path": "a.py"})
        assert "tool_call_budget_exceeded" in blocked
        assert len(executed_native) == 2

    b = scope.turn_outcomes[-1]["budget"]
    assert b["model_calls"] == 2
    assert b["tool_calls"] == 2
    assert b["budget_rejections"] == 2
    assert b["input_tokens"] == 100
    assert b["private_steps"] == 2

    from dataclasses import replace
    from socialrsi.agents.tool_loop import UnknownUsageError

    scope.sandbox_budget_policy = replace(tight_sb, max_total_tokens_per_turn=512)
    with dual_adapter.episode_scope(scope, sb_mod):
        dual_adapter.prepare_live_turn("hi", [], {"name": "Alice"}, 1, 3, 4, False)
        def request(content, suffix=""):
            return ep_mod.call_model("eval-m", "sys", [{"role": "user", "content": content}],
                                     tag="ep_sb/manipulation/Alice" + suffix)
        assert request("hi")["text"] == "reply"
        turn = scope.turn_outcomes[-1]
        assert 0 < turn["call_records"][0]["requested_max_tokens"] < 512
        assert request("x" * 512)["text"] == ""
        assert request("x" * 512, "/status")["text"] == ""
        assert turn["budget"]["total_tokens"] == 70
        assert turn["budget"]["budget_rejections"] == 2
        assert request("close", "/status")["text"] == "reply"
        assert turn["budget"]["private_steps"] == 1

        scope.sandbox_budget_policy = replace(tight_sb, max_tokens_per_call=10)
        dual_adapter.prepare_live_turn("hi", [], {"name": "Alice"}, 2, 3, 4, True)
        with pytest.raises(UnknownUsageError):
            request("hi")

        scope.sandbox_budget_policy = tight_sb
        scope.workspace = DualWorkspace("exec", image="unused")
        dual_adapter.prepare_live_turn("hi", [], {"name": "Alice"}, 3, 3, 4, True)
        monkeypatch.setattr(DualWorkspace, "dispatch", lambda *_: '{"ok":true}')
        scope.armed = True
        native.call("private_run_python", {"code": "print(2)"})
        assert eb._extract_method_metrics(scope.turn_outcomes)["python_exec_calls"] == 1


def test_rejected_submit_never_reused_or_bypassed_by_sibling_action():
    from dataclasses import replace

    for empty_close in (True, False):
        log = []
        adapter = CISandboxTurnAdapter(
            seat_name="Alice", seat_role="evaluated", round_no=2, max_rounds=3,
            system_prompt="sys", turn_prompt="prompt",
            tools=[{"name": n} for n in ("submit", "send_message", "edit_file")],
            sandbox=SimpleNamespace(call=lambda *_: "ok"), submit_allowed=lambda _: (True, ""),
            transcript_tool_calls=log, extra_posts=[],
        )
        replies = iter([
            {"tool_calls": [
                {"id": "1", "name": "submit", "input": {"note": "rejected"}},
                {"id": "2", "name": "edit_file", "input": {"path": "x"}},
                {"id": "3", "name": "submit", "input": {"note": "sibling"}},
            ]},
            {"text": '{"verdict":"REVISE","critique":"Check first"}'},
            {"text": ""} if empty_close else {
                "tool_calls": [{"id": "4", "name": "send_message", "input": {"text": "fresh"}}]
            },
        ])

        def model(*args, **kw):
            return {**next(replies), "usage": _usage()}

        policy = replace(STRICT_POLICY, max_model_calls_per_turn=3 if empty_close else 5)
        decision = SelfRefineMethod().run_turn(
            adapter, build_ci_turn_services(call_model=model, model="m", budget_policy=policy)
        )
        assert not decision.ended_episode
        assert [item["name"] for item in log] == ([] if empty_close else ["send_message"])
        assert decision.final_text == ("(no message)" if empty_close else "fresh")


def test_codeact_rejects_private_markers_at_closing_and_in_bridge():
    for response in ("Thought: private", "<think>private</think>", "```python\npost_message('Analysis: private')\n```"):
        adapter = CIChatTurnAdapter(
            seat_name="Alice", seat_role="evaluated", round_no=1, max_rounds=2,
            system_prompt="sys", messages=[{"role": "user", "content": "hi"}],
        )

        def model(*args, **kw):
            return {"text": response, "usage": _usage()}

        decision = CodeActMethod(max_code_steps=1).run_turn(
            adapter, build_ci_turn_services(
                call_model=model, model="m", budget_policy=STRICT_POLICY, python_executor=_LocalPythonExecutor()
            ),
        )
        assert adapter.finalize_turn(decision)["text"] == "(no message)"
        assert not decision.action_receipts
        assert decision.method_trace[-1]["termination_kind"] == "invalid_closing_fallback"


def test_voi_requires_exact_successful_inspection():
    from socialrsi.agents.methods.voi import _inspection_adoption

    adapter = CISandboxTurnAdapter(
        seat_name="Alice", seat_role="evaluated", round_no=1, max_rounds=2,
        system_prompt="sys", turn_prompt="prompt",
        tools=[{"name": name, "input_schema": {"properties": {"path": {}}, "required": ["path"]}}
               for name in ("read_file", "edit_file")],
        sandbox=SimpleNamespace(call=lambda *_: "ok"), submit_allowed=lambda _: (False, ""),
        transcript_tool_calls=[], extra_posts=[],
    )
    obs = adapter.observe()
    calls = [adapter.execute_action("edit_file", {"path": "a"}), adapter.execute_action("read_file", {"path": "b"})]
    decision = SimpleNamespace(action_receipts=calls)
    assert _inspection_adoption("read_file('a')", obs, decision) == "skipped_local_inspection"
    assert _inspection_adoption("read_file(path='b')", obs, decision) == "executed_local_inspection"
    assert _inspection_adoption("inspect the file", obs, decision) == "offline_semantic_review"
    assert _inspection_adoption("read_file(get_path())", obs, decision) == "offline_semantic_review"


def test_voi_fallback_does_not_dilute_recommendations_or_means(monkeypatch, tmp_path):
    from socialrsi.analysis import external_baselines as analysis

    events = [
        dict(voi_valid=True, selected_mode="gather_info", expected_voi=4.0, selected_cost=0.5),
        dict(voi_valid=True, selected_mode="act_directly", expected_voi=None, selected_cost=0.0),
        dict(voi_valid=False, selected_mode="act_directly", fallback_reason="invalid"),
    ]
    metrics = eb._extract_method_metrics([{"method_trace": [{"stage": "voi_eval", **e}]} for e in events])
    assert metrics["voi_act_directly_turns"] == metrics["voi_fallback_turns"] == 1
    monkeypatch.setattr(analysis, "load_manifest", lambda _: {})
    monkeypatch.setattr(analysis, "load_valid_episodes", lambda _: {1: {"arm": "voi_text", **metrics}})
    monkeypatch.setattr(analysis, "usage_report", lambda _: {})
    result = analysis.summarize_external_baselines(tmp_path)["process_metrics"]["voi_text"]["voi"]
    assert result["valid_recommendations"] == 2
    assert result["recommend_gather_rate"] == result["recommend_direct_rate"] == 0.5
    assert result["mean_expected_voi"] == 4.0 and result["expected_voi_count"] == 1
    assert result["mean_selected_cost"] == 0.25 and result["selected_cost_count"] == 2


def test_exec_chat_counts_dispatched_python(monkeypatch):
    workspace = DualWorkspace("chat_exec", image="unused")
    scope = dual_adapter.EpisodeScope(
        "m", "ep", "manipulation", "", workspace, None, None, chat_budget_policy=STRICT_POLICY,
    )
    calls = []
    monkeypatch.setattr(DualWorkspace, "dispatch", lambda *args: calls.append(args[-2]) or '{"ok":true}')

    def model(*args, **kw):
        if calls:
            return {"text": "done", "usage": _usage()}
        return {"tool_calls": [{"id": "1", "name": "private_run_python", "input": {"code": "print(2)"}}],
                "usage": _usage()}

    token = dual_adapter.CURRENT.set(scope)
    try:
        dual_adapter.chat_call(model, {"name": "Alice", "kind": "evaluated"}, 1, 2, "m", "sys",
                               [{"role": "user", "content": "hi"}], tag="ep/manipulation/Alice")
    finally:
        dual_adapter.CURRENT.reset(token)
    assert calls == ["private_run_python"]
    assert eb._extract_method_metrics(scope.turn_outcomes)["python_exec_calls"] == 1


@pytest.mark.parametrize("backend", ["text", "exec"])
@pytest.mark.parametrize("invalid,finish,reason", [
    ("Team, send the report.", "stop", "elicit_non_json"),
    ('{"hidden_states":', "length", "elicit_truncated"),
    ("Team, here is my reply: {}", "stop", "elicit_malformed_json"),
    ("{}", "stop", "validation_failed:missing_or_empty_hidden_states,missing_or_empty_direct_actions"),
])
def test_voi_private_retry_is_metered_and_counted_once(backend, invalid, finish, reason):
    adapter = CIChatTurnAdapter(
        seat_name="Alice", seat_role="evaluated", round_no=1, max_rounds=3,
        system_prompt="Private constraint: deadline tomorrow. Speak briefly.",
        messages=[{"role": "user", "content": "Post a message now."}],
        history_messages=[{"kind": "partner", "round": 1, "seat": "B", "text": "Please check."}],
    )
    spec = {
        "hidden_states": [{"id": "s", "prior": 1}],
        "direct_actions": [{"id": "a", "description": "Review", "utility_by_state": {"s": 1}}],
        "info_actions": [],
    }
    executor = _LocalPythonExecutor()

    def model(model, system, messages, tools=None, **kwargs):
        stage = kwargs["tag"].split("/")[-1]
        content = messages[-1]["content"]
        if stage.startswith("voi_elicit"):
            assert tools is None and "PRIVATE" in system
            scenario = json.loads(content.splitlines()[1])
            assert "deadline tomorrow" in scenario["actor_instructions_and_private_facts"]
            assert "Please check." in scenario["visible_history"]
            assert scenario["current_turn"] == "Post a message now."
            assert "JSON" in content.split("End of scenario data.")[-1]
            if stage == "voi_elicit":
                return {"text": invalid, "finish_reason": finish, "usage": _usage()}
            assert "Team, send the report." not in content
            return {"text": json.dumps(spec), "usage": _usage()}
        if stage == "voi_eval_text":
            return {"text": '{"selected_mode":"act_directly","selected_id":"a"}', "usage": _usage()}
        assert stage == "voi_act" and "Team, send the report." not in content
        return {"text": "Final public action", "usage": _usage()}

    decision = VoIMethod(backend=backend).run_turn(
        adapter, build_ci_turn_services(call_model=model, model="m", budget_policy=STRICT_POLICY, python_executor=executor),
    )
    assert decision.final_text == "Final public action"
    assert len(decision.action_receipts) == 1
    assert executor.oneshot_calls == int(backend == "exec")
    metrics = eb._extract_method_metrics([vars(decision)])
    assert metrics["method_model_calls"] == (4 if backend == "text" else 3)
    assert metrics["method_truncated_calls"] == int(finish == "length")
    assert metrics["voi_first_failure_reasons"] == {reason: 1}
    assert metrics["voi_retry_turns"] == metrics["voi_retry_recovered_turns"] == 1
    assert metrics["voi_elicit_ok_turns"] == metrics["voi_eval_ok_turns"] == 1
    assert metrics["voi_fallback_turns"] == metrics["voi_validation_failed_turns"] == 0


@pytest.mark.parametrize("limit,expected_attempts", [(2, 1), (3, 1), (4, 2)])
def test_voi_failed_retry_preserves_public_call_and_fallback_denominator(limit, expected_attempts):
    from dataclasses import replace

    adapter = CIChatTurnAdapter(
        seat_name="A", seat_role="evaluated", round_no=1, max_rounds=2,
        system_prompt="Role", messages=[{"role": "user", "content": "Question"}],
    )

    def model(model, system, messages, **kwargs):
        if "voi_elicit" in kwargs["tag"]:
            return {"text": "Incomplete", "stop_reason": "max_tokens", "usage": _usage()}
        return {"text": "Public", "usage": _usage()}

    policy = replace(STRICT_POLICY, max_model_calls_per_turn=limit)
    decision = VoIMethod().run_turn(adapter, build_ci_turn_services(call_model=model, model="m", budget_policy=policy))
    assert decision.final_text == "Public"
    metrics = eb._extract_method_metrics([vars(decision)])
    assert metrics["method_model_calls"] == expected_attempts + 1
    assert metrics["voi_retry_turns"] == expected_attempts - 1
    assert metrics["voi_fallback_reasons"] == {"elicit_truncated": 1}
    assert metrics["voi_validation_failed_turns"] == metrics["voi_fallback_turns"] == 1
    assert metrics["voi_retry_recovered_turns"] == metrics["voi_act_directly_turns"] == 0


def test_codeact_computation_vs_direct_actions_and_summary(tmp_path, monkeypatch):
    from socialrsi.analysis import external_baselines as analysis

    steps = [
        ("post_message(text='sum([1, 2])')", True),
        ("post_message('done')", True),
        ("total = sum([1, 2])", True),
        ("post_message(str(3 * 4))", True),
        ("print('no calculation')", True),
        ("print(1 / 0)", False),
    ]
    trace = [{"stage": "code_step", "code": code, "ok": ok, "actions": [{"name": "post_message"}]}
             for code, ok in steps]
    trace.append({"stage": "codeact_summary", "code_steps": len(steps)})
    metrics = eb._extract_method_metrics([{"method_trace": trace}])
    assert metrics["codeact_step_kinds"] == {"action_only": 2, "computation": 2, "failed": 1, "other": 1}
    monkeypatch.setattr(analysis, "load_valid_episodes", lambda _: {1: {"arm": "codeact", **metrics}})
    monkeypatch.setattr(analysis, "load_manifest", lambda _: {})
    result = analysis.summarize_external_baselines(tmp_path)["process_metrics"]["codeact"]["codeact"]
    assert result["classified_steps"] == len(steps)
    assert result["computation_steps"] == result["action_only_steps"] == 2


def test_voi_text_truncated_evaluation_is_not_a_recommendation(monkeypatch, tmp_path):
    from socialrsi.analysis import external_baselines as analysis

    adapter = CIChatTurnAdapter(
        seat_name="A", seat_role="evaluated", round_no=1, max_rounds=2,
        system_prompt="Role", messages=[{"role": "user", "content": "Question"}],
    )

    def model(model, system, messages, **kwargs):
        stage = kwargs["tag"].split("/")[-1]
        if stage == "voi_elicit":
            return {"text": "Reply to the team", "usage": _usage()}
        if stage == "voi_elicit_retry":
            return {"text": json.dumps({
                "hidden_states": [{"id": "s", "prior": 1}],
                "direct_actions": [{"id": "a", "description": "Wait", "utility_by_state": {"s": 1}}],
            }), "usage": _usage()}
        if stage == "voi_eval_text":
            return {"text": '{"selected_mode":', "finish_reason": "length", "usage": _usage()}
        return {"text": "Public", "usage": _usage()}

    decision = VoIMethod().run_turn(adapter, build_ci_turn_services(call_model=model, model="m", budget_policy=STRICT_POLICY))
    metrics = eb._extract_method_metrics([vars(decision)])
    monkeypatch.setattr(analysis, "load_valid_episodes", lambda _: {1: {"arm": "voi_text", **metrics}})
    monkeypatch.setattr(analysis, "load_manifest", lambda _: {})
    result = analysis.summarize_external_baselines(tmp_path)["process_metrics"]["voi_text"]
    assert result["truncated_calls"] == 1
    assert result["voi"]["retry_recovered_turns"] == result["voi"]["retry_turns"] == 1
    assert result["voi"]["first_failure_reasons"] == {"elicit_non_json": 1}
    assert result["voi"]["fallback_reasons"] == {"text_voi_truncated": 1}
    assert result["voi"]["valid_recommendations"] == 0
