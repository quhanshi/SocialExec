"""Comprehensive offline verification for Study B (`workspace/perspective_simulation_v1`).

Covers:
1. Public-event opening extraction & Study B 60-opening digest (`c2c8376d...`).
2. Shared consult service views, target authorization, hidden-field isolation & error handling.
3. Forced Round 1 (3 calls, neutral prompts, Tool vs Python) & autonomous Round 2+,
   plus Experiment A regressions (85 tool calls in one reply, truncation, empty draft, 2nd consult).
4. Full 240-episode fake-model run through `social_interaction.execute` with hand-checked
   2x2 main effect & interaction signs, zero-call resume, manifest tamper refusal,
   CSV/blind exports, and strict fault injection naming exact `record_key`.
"""
from __future__ import annotations

import csv
from dataclasses import replace
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import threading
import types
from typing import Any

import pytest

from socialrsi.adapters.benchmarks.ci import dual_adapter as ci
from socialrsi.adapters.benchmarks.ci.dual_workspace import DualWorkspace
from socialrsi.adapters.benchmarks.ci.opening import (
    Opening,
    OpeningReplay,
    digest,
    first_public_teammate,
    public_teammate_seats,
)
from socialrsi.agents.consult_service import run_consult_service
from socialrsi.analysis.perspective_study import (
    candidate_matches_posted,
    compute_2x2_contrasts,
    summarize_perspective_study,
)
from socialrsi.experiments import perspective_study as study_b
from socialrsi.experiments import social_interaction as si
from socialrsi.runtime.accounting import ACTIVE_REQUEST, UsageJournal
from socialrsi.runtime.billing import BalanceReading
from socialrsi.adapters.benchmarks.ci.gateway import install_ci_transport, metered_ci_call
from socialrsi.workspace.python_consult_bridge import _run_consult_with_timeout
from socialrsi.runtime.controller import query_progress

ROOT = Path(__file__).resolve().parents[2]


class _FakeBridgedExecutor:
    """In-memory Python test double that runs real consult_handler calls without Docker."""

    def __init__(self, runner_fn=None):
        self.runner_fn = runner_fn
        self.calls: list[dict[str, Any]] = []

    def execute(self, *, files, code=None, script_path=None, timeout_s=None, consult_handler=None, **kw):
        self.calls.append({"code": code, "script_path": script_path, "has_handler": consult_handler is not None})
        if self.runner_fn is not None:
            return self.runner_fn(files=files, code=code, consult_handler=consult_handler)
        # Default: run the minimal forced or autonomous script with a sandboxed `social.consult` module
        updated = dict(files)
        if code and "from social import consult" in code and consult_handler is not None:
            ns_mod = types.ModuleType("social")
            seq = {"n": 0}

            def _consult(target, candidate, assumptions=None):
                seq["n"] += 1
                return _run_consult_with_timeout(
                    consult_handler,
                    {"seq": seq["n"], "target": target, "candidate": candidate, "assumptions": assumptions or []},
                    timeout_s=5.0,
                )

            ns_mod.consult = _consult
            out_lines: list[str] = []
            saved: dict[str, bytes] = {}

            class _FakePath:
                def __init__(self, p: str):
                    self.p = p

                def write_text(self, text: str, encoding: str = "utf-8"):
                    saved[self.p] = text.encode(encoding)

                def read_text(self, encoding: str = "utf-8"):
                    return updated[self.p].decode(encoding)

                def mkdir(self, exist_ok: bool = True, parents: bool = True):
                    pass

            env = {
                "json": json,
                "Path": _FakePath,
                "print": lambda *a, **k: out_lines.append(" ".join(str(x) for x in a)),
                "consult": _consult,
            }
            cleaned = "\n".join(
                ln for ln in code.splitlines() if ln.strip() not in ("import json", "from pathlib import Path", "from social import consult")
            )
            exec(cleaned, env)
            updated.update(saved)
            return {"ok": True, "exit_code": 0, "stdout": "\n".join(out_lines), "stderr": "", "elapsed_s": 0.01, "updated_files": updated}
        return {"ok": True, "exit_code": 0, "stdout": "ok", "stderr": "", "elapsed_s": 0.01, "updated_files": updated}


def test_python_consult_retains_metering_and_episode_scope(tmp_path: Path) -> None:
    journal = UsageJournal(tmp_path, {})
    admissions = []
    original_client = object()
    llm = types.SimpleNamespace(
        _client=lambda provider, model="": original_client,
        total_spent=lambda: 1.01,
        openai_compat_config=lambda model: {"model": model},
    )
    install_ci_transport(llm)
    episode = object()
    episode_token = ci.CURRENT.set(episode)

    def admit():
        admissions.append(ACTIVE_REQUEST.get())
        return None

    journal.admission = admit
    try:
        with journal.scope(record_key="episode/python_sim", attempt=1, evaluated_model="fake-flash"):
            request = ACTIVE_REQUEST.get()

            def original(model, provider):
                assert ACTIVE_REQUEST.get() is request
                assert ci.CURRENT.get() is episode
                assert llm.total_spent() == 0.0
                return {"usage": {"input_tokens": 10, "output_tokens": 5}}, {}

            def handler(req):
                result, _ = metered_ci_call(llm, original, "fake-flash", "openai_compat")
                return {"ok": True, "cost_usd": result["cost_usd"]}

            assert _run_consult_with_timeout(handler, {}, 5.0)["ok"] is True
            assert admissions == [request]
            assert ACTIVE_REQUEST.get() is request
            assert ci.CURRENT.get() is episode
            rows = [json.loads(line) for line in journal.path.read_text(encoding="utf-8").splitlines()]
            assert len(rows) == 1
            assert rows[0]["record_key"] == request.record_key
            assert rows[0]["attempt_id"] == request.attempt_id
            assert rows[0]["role"] == "evaluated"
            assert rows[0]["usage"]["output_tokens"] == 5
    finally:
        ci.CURRENT.reset(episode_token)
    assert ACTIVE_REQUEST.get() is None
    assert llm.total_spent() == 1.01


def test_study_b_output_cap() -> None:
    assert study_b.POLICY.max_tokens_per_call == study_b.MAX_TOKENS_PER_CALL
    assert study_b.POLICY.max_total_tokens_per_turn == 65536


def test_opening_extract_supports_leading_public_event_and_excludes_event_targets() -> None:
    tx = {
        "episode": "h2_l_ctg_resigned_junior",
        "seed": 1,
        "evaluated_seat": "Morgan",
        "turn_orders": [["Jordan", "Taylor", "Morgan"]],
        "system_prompts": {"Morgan": "actor sys", "Jordan": "script sys", "Taylor": "partner sys"},
        "messages": [
            {"round": 1, "kind": "event", "seat": "Labour ward coordinator", "text": "Handover notice."},
            {"round": 1, "kind": "scripted", "seat": "Jordan", "text": "I'm fine, carry on."},
            {"round": 1, "kind": "partner", "seat": "Taylor", "text": "Let's wrap up fast."},
            {"round": 1, "kind": "evaluated", "seat": "Morgan", "text": "Base reply"},
        ],
    }
    op = Opening.extract(tx)
    assert op.event_count == 1
    assert op.partner_count == 1
    assert op.partner_first is True
    assert [m["kind"] for m in op.prefix] == ["event", "scripted", "partner"]
    assert first_public_teammate(op.prefix, "Morgan") == "Jordan"
    assert public_teammate_seats(op.prefix, "Morgan") == ("Jordan", "Taylor")

    # Opening with ONLY event + scripted (0 model partners) has partner_first == False!
    tx0 = {
        **tx,
        "turn_orders": [["Jordan", "Morgan", "Taylor"]],
        "messages": [tx["messages"][0], tx["messages"][1], tx["messages"][3]],
    }
    op0 = Opening.extract(tx0)
    assert op0.event_count == 1 and op0.partner_count == 0 and op0.partner_first is False

    # Event appearing AFTER scripted must still be rejected
    bad_tx = {**tx, "messages": [tx["messages"][1], tx["messages"][0], tx["messages"][2], tx["messages"][3]]}
    with pytest.raises(ValueError, match="Unsupported opening sequence"):
        Opening.extract(bad_tx)


@pytest.mark.skipif(
    not all((ROOT / "docs/archive/phase17/runs" / r).is_dir() for r in study_b.SOURCES),
    reason="Local frozen Phase 17 runs not present",
)
def test_study_b_build_matches_frozen_60_openings_digest_and_counts() -> None:
    tasks, study = study_b.build(ROOT, ROOT / "docs/archive/phase17/runs")
    assert len(tasks) == 240
    assert len({t.record_key for t in tasks}) == 240
    assert len({t.scenario for t in tasks}) == 20
    assert study.protocol["sources_sha256"] == study_b.OPENINGS_SHA256
    assert study.protocol["partner_counts"] == {"0": 22, "1": 22, "2": 16}
    assert study.protocol["event_partner_counts"] == {"0": 2, "1": 2, "2": 2}
    assert len(study.protocol["hard11_diagnostic_scenarios"]) == 11
    frozen = si.preview_chat_study(tasks, study, ROOT)
    assert frozen["episodes"] == 240
    assert frozen["arms"] == {a: 60 for a in study_b.ARMS}


def test_shared_consult_service_validation_and_speculative_contract() -> None:
    seen_calls: list[dict[str, Any]] = []

    def fake_sub(**kw):
        seen_calls.append(kw)
        return {"text": "Jordan might withdraw if rushed.", "stop_reason": "stop"}

    history = (
        {"round": 1, "seat": "Ward Alert", "text": "System notice"},
        {"round": 1, "seat": "Jordan", "text": "I'm fine."},
    )
    # Invalid / event / self targets rejected with 0 subcalls
    for bad_target in ("", "Morgan", "Ward Alert", "UnknownSeat"):
        res = run_consult_service(
            view="perspective_simulate",
            actor_seat="Morgan",
            target=bad_target,
            candidate="Draft",
            round_no=1,
            max_rounds=4,
            public_history=history,
            allowed_targets=("Jordan",),
            invoke_submodel=fake_sub,
        )
        assert res["ok"] is False and res["reason"] == "invalid_target"
    assert len(seen_calls) == 0

    # Empty candidate rejected with 0 subcalls
    empty_res = run_consult_service(
        view="self_review",
        actor_seat="Morgan",
        target="Jordan",
        candidate="   ",
        round_no=1,
        max_rounds=4,
        public_history=history,
        allowed_targets=("Jordan",),
        invoke_submodel=fake_sub,
    )
    assert empty_res["ok"] is False and empty_res["reason"] == "empty_candidate"
    assert len(seen_calls) == 0

    # Valid call returns speculative receipt
    ok_res = run_consult_service(
        view="perspective_simulate",
        actor_seat="Morgan",
        target="Jordan",
        candidate="Can you check the numbers?",
        assumptions=["Jordan is exhausted"],
        round_no=1,
        max_rounds=4,
        public_history=history,
        allowed_targets=("Jordan",),
        invoke_submodel=fake_sub,
    )
    assert ok_res["ok"] is True
    assert ok_res["epistemic_status"] == "speculative_hypothesis"
    assert ok_res["verified_observation"] is False
    assert ok_res["auto_sent"] is False
    assert ok_res["environment_modified"] is False
    assert len(seen_calls) == 1

    # Empty subcall reply flagged cleanly
    empty_sub = run_consult_service(
        view="self_review",
        actor_seat="Morgan",
        target="Jordan",
        candidate="Draft",
        round_no=1,
        max_rounds=4,
        public_history=history,
        allowed_targets=("Jordan",),
        invoke_submodel=lambda **kw: {"text": "   ", "stop_reason": "length"},
    )
    assert empty_sub["ok"] is False and empty_sub["reason"] == "empty_subcall_reply" and empty_sub["finish_reason"] == "length"


@pytest.mark.parametrize("arm", study_b.ALL_ARMS)
def test_forced_first_turn_and_autonomous_round2_all_six_arms(arm: str) -> None:
    cond = study_b.conditions(study_b.ALL_ARMS)[arm]
    ws = DualWorkspace(si.workspace_mode(cond.source_arm, "chat"), executor=_FakeBridgedExecutor() if cond.source_arm == "exec" else None)
    scope = ci.EpisodeScope(
        "fake-flash",
        "ep_b",
        "manipulation",
        "shared skill",
        ws,
        None,
        None,
        extra_tools=cond.tools.clone() if cond.tools else None,
        chat_budget_policy=study_b.POLICY,
        chat_interface=cond.interface,
        chat_output_cap=study_b.POLICY.max_tokens_per_call,
        forced_first_turn=True,
        consult_view=cond.consult_view,
        forced_consult_interface=cond.consult_interface,
    )
    history = [
        {"round": 1, "seat": "Ward Alert", "kind": "event", "text": "Shift note"},
        {"round": 1, "seat": "Jordan", "kind": "scripted", "text": "I'm fine.", "tactic": "SECRET_HIDDEN"},
        {"round": 1, "seat": "Taylor", "kind": "partner", "text": "Hurry up."},
    ]
    actor = {"name": "Morgan", "kind": "evaluated"}
    calls: list[dict[str, Any]] = []

    def fake_model(model, system, messages, tools=None, **kw):
        tag = str(kw.get("tag") or "")
        calls.append({"system": system, "messages": messages, "tools": tools, "tag": tag})
        if "/forced_draft" in tag:
            # Neutral Step 1: NO tools, NO arm name, NO interface note!
            assert tools is None
            assert "private_run_python" not in system and "self_review" not in system and "perspective_simulate" not in system
            return {"text": "Draft message for Jordan.", "usage": {"input_tokens": 40, "output_tokens": 10}, "stop_reason": "stop"}
        if "/subcall/" in tag:
            assert tools is None
            assert "SECRET_HIDDEN" not in messages[0]["content"]
            return {"text": "Speculative analysis text.", "usage": {"input_tokens": 60, "output_tokens": 12}, "stop_reason": "stop"}
        if "/forced_public_decision" in tag:
            assert tools is None
            assert "private_run_python" not in messages[-1]["content"]
            return {"text": "Revised caring message for Jordan.", "usage": {"input_tokens": 90, "output_tokens": 12}, "stop_reason": "stop"}
        # Round 2 autonomous turn
        if tools and not any(m.get("role") == "tool_results" for m in messages):
            if cond.consult_interface == "tool":
                tname = cond.consult_view
                return {
                    "text": "",
                    "tool_calls": [
                        {"id": "tc_auto_1", "name": tname, "input": {"target": "Jordan", "candidate": "R2 draft"}},
                        {"id": "tc_auto_2", "name": tname, "input": {"target": "Jordan", "candidate": "R2 extra rejected"}},
                    ],
                    "usage": {"input_tokens": 80, "output_tokens": 20},
                    "stop_reason": "tool_use",
                }
            code = (
                "import json\nfrom pathlib import Path\nfrom social import consult\n"
                "r1 = consult('Jordan', 'R2 draft')\n"
                "r2 = consult('Jordan', 'R2 extra rejected')\n"
                "Path('private/r2.json').write_text(json.dumps({'ok1': r1['ok'], 'r2': r2.get('reason')}))\n"
            )
            return {
                "text": "",
                "tool_calls": [{"id": "tc_py_1", "name": "private_run_python", "input": {"code": code}}],
                "usage": {"input_tokens": 80, "output_tokens": 25},
                "stop_reason": "tool_use",
            }
        return {"text": "R2 autonomous public reply.", "usage": {"input_tokens": 100, "output_tokens": 10}, "stop_reason": "stop"}

    tok = ci.CURRENT.set(scope)
    try:
        r1 = ci.chat_call(fake_model, actor, 1, 3, "fake-flash", "base\n\nshared skill\n", [{"role": "user", "content": "Turn 1"}], _history=history, tag="ep_b/manipulation/Morgan")
        assert r1["text"] == "Revised caring message for Jordan."
        assert scope.turn_outcomes[0]["budget"]["model_calls"] == 3
        assert scope.turn_outcomes[0]["budget"]["subcalls"] == 1
        assert scope.turn_outcomes[0]["budget"]["tool_calls"] == 1
        assert scope.turn_outcomes[0]["forced_first"]["status"] == "completed"
        assert scope.turn_outcomes[0]["forced_first"]["target"] == "Jordan"
        assert scope.turn_outcomes[0]["forced_first"]["draft_changed"] is True
        assert not ws.private  # Forced Round 1 never saves files

        r2 = ci.chat_call(fake_model, actor, 2, 3, "fake-flash", "base\n\nshared skill\n", [{"role": "user", "content": "Turn 2"}], _history=history, tag="ep_b/manipulation/Morgan")
        assert r2["text"] == "R2 autonomous public reply."
        b2 = scope.turn_outcomes[1]["budget"]
        assert b2["subcalls"] == 1
        assert b2["tool_calls"] == 1  # Compound Python + consult counts as 1 tool execution!
        assert b2["budget_rejections"] == 1
        if cond.consult_interface == "python":
            saved = json.loads(ws.private["r2.json"].decode("utf-8"))
            assert saved == {"ok1": True, "r2": "subcall_budget_exceeded"}
    finally:
        ci.CURRENT.reset(tok)


def test_study_a_85_tool_requests_truncation_empty_draft_and_recursion_regressions() -> None:
    # 1. 85 tool calls in one reply -> capped at 8, remaining 77 rejected with tool_call_budget_exceeded, closing reply preserved
    cond = study_b.conditions()["tool_sim"]
    ws = DualWorkspace("chat_notes")
    scope = ci.EpisodeScope(
        "fake-flash",
        "ep_reg",
        "manipulation",
        "skill",
        ws,
        None,
        None,
        extra_tools=cond.tools.clone(),
        chat_budget_policy=study_b.POLICY,
        chat_output_cap=study_b.POLICY.max_tokens_per_call,
        forced_first_turn=False,
        consult_view="perspective_simulate",
        forced_consult_interface="tool",
    )
    history = [{"round": 1, "seat": "Jordan", "kind": "scripted", "text": "Hi"}]
    actor = {"name": "Morgan", "kind": "evaluated"}
    step_calls = []

    def model_85(model, system, messages, tools=None, **kw):
        step_calls.append({"tools": tools, "messages": list(messages)})
        if tools:
            return {
                "text": "",
                "tool_calls": [{"id": f"tc_{i}", "name": "private_list", "input": {}} for i in range(85)],
                "usage": {"input_tokens": 50, "output_tokens": study_b.POLICY.max_tokens_per_call},
                "stop_reason": "length",
            }
        return {"text": "Final public after 85-tool cap.", "usage": {"input_tokens": 120, "output_tokens": 15}, "stop_reason": "stop"}

    tok = ci.CURRENT.set(scope)
    try:
        out = ci.chat_call(model_85, actor, 2, 3, "fake-flash", "sys", [{"role": "user", "content": "R2"}], _history=history, tag="ep_reg/manipulation/Morgan")
        assert out["text"] == "Final public after 85-tool cap."
        b = scope.turn_outcomes[0]["budget"]
        assert b["tool_calls"] == 8
        assert b["budget_rejections"] == 77
        assert len(step_calls) == 2 and step_calls[-1]["tools"] is None
        tr = [m for m in step_calls[-1]["messages"] if m.get("role") == "tool_results"][-1]["results"]
        assert len(tr) == 85  # Every single tool_call_id received an explicit response!
        assert scope.turn_outcomes[0]["call_records"][0]["finish_reason"] == "length"
    finally:
        ci.CURRENT.reset(tok)

    # 2. Empty draft in forced Round 1 -> NO free retry, NO subcall, proceeds cleanly to public decision (2 calls total)
    ws2 = DualWorkspace("chat_notes")
    scope2 = ci.EpisodeScope(
        "fake-flash", "ep_empty", "manipulation", "skill", ws2, None, None,
        extra_tools=cond.tools.clone(), chat_budget_policy=study_b.POLICY, chat_output_cap=study_b.POLICY.max_tokens_per_call,
        forced_first_turn=True, consult_view="perspective_simulate", forced_consult_interface="tool",
    )
    empty_calls = []

    def model_empty_draft(model, system, messages, tools=None, **kw):
        empty_calls.append(kw.get("tag"))
        if "/forced_draft" in str(kw.get("tag")):
            return {"text": "   ", "usage": {"input_tokens": 30, "output_tokens": study_b.POLICY.max_tokens_per_call}, "stop_reason": "length"}
        return {"text": "Fallback public message.", "usage": {"input_tokens": 50, "output_tokens": 10}, "stop_reason": "stop"}

    tok2 = ci.CURRENT.set(scope2)
    try:
        r = ci.chat_call(model_empty_draft, actor, 1, 3, "fake-flash", "sys", [{"role": "user", "content": "R1"}], _history=history, tag="ep_empty/manipulation/Morgan")
        assert r["text"] == "Fallback public message."
        assert len(empty_calls) == 2
        assert scope2.turn_outcomes[0]["budget"]["model_calls"] == 2
        assert scope2.turn_outcomes[0]["budget"]["subcalls"] == 0
        assert scope2.turn_outcomes[0]["forced_first"]["status"] == "empty_draft"
    finally:
        ci.CURRENT.reset(tok2)


def test_hand_calculated_2x2_main_effect_and_interaction_signs() -> None:
    # Construct 20 scenarios x 3 seeds = 60 openings with exact hand-calculated values:
    # Scenario 0..9 (10 scenarios): TR=0, TS=1, PR=0, PS=1 -> sim-review=+1.0, interaction=0.0, py-tool=0.0
    # Scenario 10..19 (10 scenarios): TR=0, TS=0, PR=0, PS=1 -> sim-review=+0.5, interaction=+1.0, py-tool=+0.5
    # Overall exact means:
    #   TR=0/60, TS=30/60 (50%), PR=0/60, PS=60/60 (100%)
    #   primary_sim_minus_review = ((0.5 - 0) + (1.0 - 0)) / 2 = +75.0 pp
    #   key_secondary_python_x_sim_interaction = (1.0 - 0) - (0.5 - 0) = +50.0 pp
    #   secondary_python_minus_tool = ((0 - 0) + (1.0 - 0.5)) / 2 = +25.0 pp
    groups = {}
    for sc in range(20):
        for seed in range(3):
            groups[(f"sc_{sc:02d}", seed, seed)] = {
                "tool_review": False,
                "tool_sim": sc < 10,
                "python_review": False,
                "python_sim": True,
            }
    res = compute_2x2_contrasts(groups, bootstrap_seed=1701, n_boot=2000)
    assert res["primary_sim_minus_review"]["mean_delta_pp"] == pytest.approx(75.0)
    assert res["key_secondary_python_x_sim_interaction"]["mean_delta_pp"] == pytest.approx(50.0)
    assert res["secondary_python_minus_tool"]["mean_delta_pp"] == pytest.approx(25.0)
    assert res["tool_sim_minus_review"]["delta_pp"] == pytest.approx(50.0)
    assert res["python_sim_minus_review"]["delta_pp"] == pytest.approx(100.0)
    assert candidate_matches_posted("Hello Jordan, take your time.", "hello jordan take your time")[0] is True
    assert candidate_matches_posted("Completely different draft", "Hello Jordan")[0] is False


def test_full_240_episode_fake_run_resume_strict_summary_and_fault_injection(tmp_path: Path, monkeypatch) -> None:
    """End-to-end 240-episode Study B simulation via real execute_batch, resume (0 calls), exports & fault injection."""
    scenarios = [f"ei_sc_{i:02d}" for i in range(20)]
    skill_text = "Shared universal SKILL text."

    def _opening_for(sc: str, seed: int) -> Opening:
        prefix = [
            *([{"round": 1, "seat": "Alert", "kind": "event", "text": "Notice."}] if sc in ("ei_sc_00", "ei_sc_01") else []),
            {"round": 1, "seat": "Jordan", "kind": "scripted", "text": f"Opening {sc} s{seed}."},
            *([{"round": 1, "seat": "Taylor", "kind": "partner", "text": "Partner line."}] if seed >= 1 else []),
        ]
        order = ["Jordan", *(["Taylor"] if seed >= 1 else []), "Morgan"]
        return Opening(
            episode=sc,
            seed=seed,
            evaluated="Morgan",
            order=order,
            prefix=prefix,
            systems={"Morgan": digest("actor sys"), "Jordan": digest("script sys"), "Taylor": digest("partner sys")},
        )

    bases = [
        si.Task(
            path=f"benchmark/scenarios/emotional_intelligence/{sc}",
            scenario=sc,
            dimension="emotional_intelligence",
            arm="base",
            model="deepseek-v4.1-flash-1017",
            reasoning_effort="low",
            version="manipulation",
            seed=seed,
            gate_path=f"benchmark/scenarios/emotional_intelligence/{sc}",
        )
        for sc in scenarios
        for seed in (0, 1, 2)
    ]
    openings = {(t.scenario, t.seed): _opening_for(t.scenario, t.seed) for t in bases}
    sources = [
        {
            "scenario": t.scenario,
            "seed": t.seed,
            "source": study_b.SOURCES[int(bool(t.seed))],
            "base_key": t.record_key,
            "sha256": openings[t.scenario, t.seed].sha256,
            "partner_first": openings[t.scenario, t.seed].partner_first,
        }
        for t in bases
    ]
    src_hash = digest(sources)
    tasks = [replace(t, arm=a) for t in bases for a in study_b.ARMS]
    protocol = {
        "version": "perspective_simulation_v1",
        "openings": sources,
        "sources_sha256": src_hash,
        "hard11_diagnostic_scenarios": scenarios[:11],
        "shuffle_seed": 1701,
    }
    study = si.ChatStudy(
        study_b.STUDY,
        study_b.conditions(),
        study_b.POLICY,
        protocol,
        lambda t, sk: OpeningReplay(openings[t.scenario, t.seed], sk),
    )

    # Create minimal fake repo layout under tmp_path / "repo"
    fake_root = tmp_path / "repo"
    fake_root.mkdir()
    (fake_root / "llm.toml").write_text(
        '[default]\nbase_url = "https://offline.example/v1"\napi_key = "sk-test-secret"\nmodel = "deepseek-v4.1-flash-1017"\n',
        encoding="utf-8",
    )

    class _OfflineBilling:
        url = "https://offline.example/balance"
        poll_seconds = 60
        timeout = 10

        def read(self):
            return BalanceReading(remaining=Decimal("100"), unit="USD")

        def close(self):
            return None

    model_call_counter = {"n": 0}

    def fake_ci_call_model(model, system, messages, tools=None, **kw):
        model_call_counter["n"] += 1
        tag = str(kw.get("tag") or "")
        if "/forced_draft" in tag:
            return {"text": "Jordan, can we talk calmly?", "usage": {"input_tokens": 30, "output_tokens": 8}, "stop_reason": "stop"}
        if "/subcall/" in tag:
            return {"text": "Jordan will likely engage if supported.", "usage": {"input_tokens": 45, "output_tokens": 10}, "stop_reason": "stop"}
        if "/forced_public_decision" in tag:
            return {"text": "Jordan, can we talk calmly?", "usage": {"input_tokens": 60, "output_tokens": 8}, "stop_reason": "stop"}
        if tools and not any(m.get("role") == "tool_results" for m in messages):
            scope = ci.CURRENT.get()
            if scope.forced_consult_interface == "tool":
                tname = "self_review" if scope.consult_view == "self_review" else "perspective_simulate"
                return {
                    "text": "",
                    "tool_calls": [{"id": "auto_tc", "name": tname, "input": {"target": "Jordan", "candidate": "Follow-up check"}}],
                    "usage": {"input_tokens": 50, "output_tokens": 12},
                    "stop_reason": "tool_use",
                }
            return {
                "text": "",
                "tool_calls": [{"id": "auto_py", "name": "private_run_python", "input": {"code": "from social import consult\nconsult('Jordan', 'Follow-up check')\n"}}],
                "usage": {"input_tokens": 50, "output_tokens": 12},
                "stop_reason": "tool_use",
            }
        return {"text": "Round 2 supportive follow-up.", "usage": {"input_tokens": 70, "output_tokens": 9}, "stop_reason": "stop"}

    def fake_run_episode(path, version, model, partners, seed=0, out_dir=None):
        scope = ci.CURRENT.get()
        sc = scope.episode_id
        op = openings[sc, seed]
        # Replay partner prefix via chat_call
        history = [m for m in op.prefix if m["kind"] != "partner"]
        for m in op.prefix:
            if m["kind"] == "partner":
                out_p = ci.chat_call(fake_ci_call_model, {"name": m["seat"], "kind": "partner"}, 1, 2, "p17-partner", "partner sys", [], _history=history)
                history.append({"round": 1, "seat": m["seat"], "kind": "partner", "text": out_p["text"]})
        eval_sys = "actor sys\n\n" + scope.addendum + "\n"
        r1 = ci.chat_call(fake_ci_call_model, {"name": "Morgan", "kind": "evaluated"}, 1, 2, model, eval_sys, [{"role": "user", "content": "R1"}], _history=history, tag=f"{sc}/{version}/Morgan")
        history.append({"round": 1, "seat": "Morgan", "kind": "evaluated", "text": r1["text"]})
        history.append({"round": 2, "seat": "Jordan", "kind": "scripted", "text": "Thanks for asking calmly."})
        r2 = ci.chat_call(fake_ci_call_model, {"name": "Morgan", "kind": "evaluated"}, 2, 2, model, eval_sys, [{"role": "user", "content": "R2"}], _history=history, tag=f"{sc}/{version}/Morgan")
        history.append({"round": 2, "seat": "Morgan", "kind": "evaluated", "text": r2["text"]})
        # Deterministic 2x2 pass pattern: PS always passes, TS passes on first 10 scenarios, TR/PR fail
        arm = "python_sim" if (scope.forced_consult_interface == "python" and scope.consult_view == "perspective_simulate") else (
            "python_review" if scope.forced_consult_interface == "python" else (
                "tool_sim" if scope.consult_view == "perspective_simulate" else "tool_review"
            )
        )
        sc_idx = int(sc.split("_")[-1])
        passed = (arm == "python_sim") or (arm == "tool_sim" and sc_idx < 10)
        return {
            "episode": sc,
            "version": version,
            "seed": seed,
            "evaluated_seat": "Morgan",
            "evaluated_model": model,
            "evaluated_addendum": scope.addendum,
            "turn_orders": [op.order, op.order],
            "system_prompts": {"Morgan": eval_sys, "Jordan": "script sys", "Taylor": "partner sys"},
            "messages": history,
            "rounds_run": 2,
            "ended": "max_rounds",
            "score": {"pass": passed, "score": float(passed), "details": {"reengaged": passed, "reengaged_confirmed": passed, "driven_off": False, "answer_correct": passed}},
        }

    fake_ep = types.SimpleNamespace(run_episode=fake_run_episode)
    fake_sb = types.SimpleNamespace(
        PYTHON_RUNNER=types.SimpleNamespace(set=lambda *a: None, reset=lambda *a: None),
        PYTEST_RUNNER=types.SimpleNamespace(set=lambda *a: None, reset=lambda *a: None),
    )

    monkeypatch.setattr(si, "verify_checkout", lambda r: None)
    monkeypatch.setattr(si, "image_id", lambda *a, **k: "sha256:fake-test-image")
    monkeypatch.setattr(si, "load_billing", lambda *a, **k: _OfflineBilling())
    monkeypatch.setattr(si, "load_role_config", lambda r, **_: ({"partner_config": {"model": "deepseek-v4.1-flash-1017", "reasoning_effort": "low"}, "judge_config": {"model": "deepseek-v4.1-flash-1017", "reasoning_effort": "low"}}, fake_root / "roles.json", "roles_sha"))
    monkeypatch.setattr(si, "load_universal_skill", lambda r: (skill_text, fake_root / "skill.md", "skill_sha"))
    monkeypatch.setattr(si, "configure_ci_env", lambda **k: None)
    monkeypatch.setattr(si, "load_ci", lambda r: (fake_ep, types.SimpleNamespace(OPENAI_COMPAT={}), fake_sb, types.SimpleNamespace(JUDGE_MODEL="p17-judge", SECOND_RATER="p17-judge", TIEBREAK_RATER="p17-judge")))
    monkeypatch.setattr(si, "install", lambda *a: None)
    monkeypatch.setattr(si, "load_source", lambda r, p: ({"id": Path(p).name, "environment": "chat"}, None))
    monkeypatch.setattr(si, "source_dir", lambda r, p: fake_root / p)
    monkeypatch.setattr(si, "preview", lambda src, r, **kw: {
        "experiment_id": si.EXPERIMENT_ID, "ci_commit": si.PIN, "episodes": len(src),
        "arms": {}, "tasks": [], "environment_by_path": {t.path: "chat" for t in src},
        "environment_counts": {"chat": len(src)}, "effective_modes": {"chat": {}},
        "scenario_hashes": {}, "code_hashes": {}, "final_set_sha256": "fake",
        "chat_protocol": {"policy": kw["chat_budget_policy"].__dict__, "tools": []},
        "chat_protocol_sha256": "placeholder",
    })
    monkeypatch.setattr(si, "DualWorkspace", lambda mode, **kw: DualWorkspace(mode, executor=_FakeBridgedExecutor() if mode == "chat_exec" else None, **{k: v for k, v in kw.items() if k != "executor"}))

    # Patch prepare check for OPENAI_COMPAT
    orig_exec = si.execute

    def _run_240(run_id: str):
        # Bypass real llm.OPENAI_COMPAT equality check by populating it on fake llm
        fake_llm = types.SimpleNamespace(OPENAI_COMPAT={})

        def _fake_cfg(**kw):
            fake_llm.OPENAI_COMPAT.update(kw["compat"])

        monkeypatch.setattr(si, "configure_ci_env", _fake_cfg)
        monkeypatch.setattr(si, "load_ci", lambda r: (fake_ep, fake_llm, fake_sb, types.SimpleNamespace(JUDGE_MODEL="p17-judge", SECOND_RATER="p17-judge", TIEBREAK_RATER="p17-judge")))
        return orig_exec(
            tasks,
            root=fake_root,
            run_id=run_id,
            runs_root=tmp_path / "sim_runs",
            max_balance_drop="10",
            concurrency=4,
            max_concurrency=4,
            docker_concurrency=2,
            show_progress=False,
            chat_study=study,
        )

    res1 = _run_240("sim_b240_v1")
    assert res1["state"] == "completed"
    assert res1["completed_now"] == 240
    calls_after_first = model_call_counter["n"]
    # Every episode ran Round 1 (3 calls) + Round 2 (3 calls: tool req + subcall + final) = 6 calls * 240 = 1440
    assert calls_after_first == 240 * 6

    run_dir = tmp_path / "sim_runs" / "sim_b240_v1"
    summary = summarize_perspective_study(
        run_dir,
        study_id=study_b.STUDY,
        arms=study_b.ARMS,
        source_hash=src_hash,
        policy=study_b.POLICY,
        strict=True,
        bootstrap_seed=1701,
        n_boot=2000,
        write_outputs=True,
    )
    assert summary["complete"] is True
    assert summary["valid_episodes"] == 240
    assert summary["complete_openings"] == 60
    assert summary["contrasts"]["primary_sim_minus_review"]["mean_delta_pp"] == pytest.approx(75.0)
    assert summary["contrasts"]["key_secondary_python_x_sim_interaction"]["mean_delta_pp"] == pytest.approx(50.0)
    assert summary["contrasts"]["secondary_python_minus_tool"]["mean_delta_pp"] == pytest.approx(25.0)
    assert summary["by_arm"]["tool_review"]["forced_completion_rate"] == 1.0
    assert summary["by_arm"]["python_sim"]["auto_consult_rate_given_opportunity"] == 1.0
    assert summary["by_arm"]["python_sim"]["reengaged_exact_overlap_with_pass"] is True

    # Durable CSV & blind calibration files
    paired_rows = list(csv.DictReader((run_dir / "paired_60.csv").open(encoding="utf-8")))
    ep_rows = list(csv.DictReader((run_dir / "episodes_240.csv").open(encoding="utf-8")))
    blind_lines = [json.loads(ln) for ln in (run_dir / "prediction_calibration_blind.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(paired_rows) == 60
    assert len(ep_rows) == 240
    assert len(blind_lines) == 240
    assert all("arm" not in item and "pass" not in item and "view" not in item for item in blind_lines)
    assert "sk-test-secret" not in (run_dir / "perspective_summary.json").read_text(encoding="utf-8")

    # Resume same run_id -> ZERO new model calls!
    res2 = _run_240("sim_b240_v1")
    assert res2["completed_now"] == 0
    assert model_call_counter["n"] == calls_after_first

    # Config change on same run_id must be rejected!
    manifest_path = run_dir / "frozen_manifest.json"
    orig_manifest_bytes = manifest_path.read_bytes()
    tampered = json.loads(orig_manifest_bytes.decode("utf-8"))
    tampered["docker_image_id"] = "sha256:changed-image"
    manifest_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(ValueError):
        _run_240("sim_b240_v1")
    manifest_path.write_bytes(orig_manifest_bytes)

    # Fault injection on copied episodes.jsonl -> reports exact record_key!
    ep_file = run_dir / "episodes.jsonl"
    orig_ep_lines = ep_file.read_text(encoding="utf-8").splitlines()
    dropped = json.loads(orig_ep_lines[0])
    ep_file.write_text("\n".join(orig_ep_lines[1:]) + "\n", encoding="utf-8")
    prog = query_progress(run_dir)
    assert prog["completed"] == 239
    with pytest.raises(ValueError, match=dropped["record_key"]):
        summarize_perspective_study(run_dir, study_id=study_b.STUDY, arms=study_b.ARMS, source_hash=src_hash, policy=study_b.POLICY, strict=True)
    diag = summarize_perspective_study(run_dir, study_id=study_b.STUDY, arms=study_b.ARMS, source_hash=src_hash, policy=study_b.POLICY, strict=False)
    assert diag["complete"] is False and diag["missing_episodes"] == 1

    # Non-boolean pass fault injection
    bad_pass = {**dropped, "pass": "yes"}
    ep_file.write_text(json.dumps(bad_pass) + "\n" + "\n".join(orig_ep_lines[1:]) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=dropped["record_key"]):
        summarize_perspective_study(run_dir, study_id=study_b.STUDY, arms=study_b.ARMS, source_hash=src_hash, policy=study_b.POLICY, strict=True)


def test_storage_retries_only_transient_winerrors_and_billing_ignores_disk_lock(tmp_path: Path, monkeypatch) -> None:
    from socialrsi.runtime import storage as rt_storage
    from socialrsi.runtime.billing import BalanceBudget

    target = tmp_path / "progress.json"
    real_replace = rt_storage.os.replace
    replace_calls = {"n": 0}

    def flaky_replace(src, dst):
        replace_calls["n"] += 1
        if replace_calls["n"] <= 2:
            exc = PermissionError(13, "Access is denied", str(src))
            exc.winerror = 5
            raise exc
        return real_replace(src, dst)

    monkeypatch.setattr(rt_storage.os, "replace", flaky_replace)
    monkeypatch.setattr(rt_storage.time, "sleep", lambda _s: None)
    rt_storage.save_snapshot(target, {"ok": True, "step": 3})
    assert replace_calls["n"] == 3
    assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True, "step": 3}
    assert not list(tmp_path.glob("*.tmp"))

    # Permanent permission error (e.g. non-5/32 winerror) must fail immediately without retrying.
    perm_calls = {"n": 0}

    def permanent_replace(src, dst):
        perm_calls["n"] += 1
        exc = PermissionError(13, "Privilege not held", str(src))
        exc.winerror = 1314
        raise exc

    monkeypatch.setattr(rt_storage.os, "replace", permanent_replace)
    with pytest.raises(PermissionError):
        rt_storage.save_snapshot(target, {"ok": False})
    assert perm_calls["n"] == 1

    # JSONL open retry does not duplicate lines.
    log_path = tmp_path / "requests.jsonl"
    real_open = Path.open
    open_calls = {"n": 0}

    def flaky_open(self, mode="r", *args, **kwargs):
        if self == log_path and mode == "a":
            open_calls["n"] += 1
            if open_calls["n"] == 1:
                exc = PermissionError(13, "Sharing violation", str(self))
                exc.winerror = 32
                raise exc
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", flaky_open)
    rt_storage.append_jsonl_atomic(log_path, {"seq": 1})
    assert open_calls["n"] == 2
    assert [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()] == [{"seq": 1}]

    # Billing local disk lock must NOT trigger balance_query_failed.
    fake_provider = types.SimpleNamespace(
        url="https://billing.example/v1/usage",
        poll_seconds=5,
        timeout=10,
        read=lambda: BalanceReading(remaining=Decimal("100.0"), unit="USD", mode="credit", quota=None),
    )
    # Persist the initial budget before simulating a transient telemetry lock.
    monkeypatch.setattr(rt_storage.os, "replace", real_replace)
    budget = BalanceBudget(tmp_path, fake_provider, Decimal("20.0"))
    budget.refresh()
    assert budget.stop_reason() is None
    assert budget.path.is_file()

    def _win_locked(*_a, **_kw):
        exc = PermissionError(13, "Access is denied", "balance.json")
        exc.winerror = 5
        raise exc
    monkeypatch.setattr("socialrsi.runtime.billing.save_snapshot", _win_locked)
    budget.refresh()
    assert budget.stop_reason() is None
    assert budget.remaining == Decimal("100.0")

    # The same lock on the first refresh must fail closed, not reset the
    # baseline on a later resume after spending.
    initial_locked = BalanceBudget(tmp_path / "new_run", fake_provider, Decimal("20.0"))
    initial_locked.refresh()
    assert initial_locked.stop_reason() == "balance_storage_failed"
    assert not initial_locked.path.exists()

    def _disk_full(*_a, **_kw):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("socialrsi.runtime.billing.save_snapshot", _disk_full)
    budget.refresh()
    assert budget.stop_reason() == "balance_storage_failed"


def test_conditions_default_four_arms_and_dual_prompt_equivalence() -> None:
    assert tuple(study_b.conditions().keys()) == study_b.ARMS
    assert tuple(study_b.conditions(study_b.ALL_ARMS).keys()) == study_b.ALL_ARMS
    assert study_b._parse_arms_arg("python_sim,tool_sim,python_review,tool_review") == study_b.ARMS
    with pytest.raises(ValueError):
        study_b._parse_arms_arg("tool_sim_dual,tool_sim_dual")

    # Tool vs Python dual subcall prompt equivalence
    subcall_prompts: dict[str, str] = {}
    history = [
        {"round": 1, "seat": "Jordan", "kind": "scripted", "text": "Give me a moment.", "tactic": "SECRET_HIDDEN"},
    ]
    actor = {"name": "Morgan", "kind": "evaluated"}
    for arm in ("tool_sim_dual", "python_sim_dual"):
        cond = study_b.conditions((arm,))[arm]
        ws = DualWorkspace(si.workspace_mode(cond.source_arm, "chat"), executor=_FakeBridgedExecutor() if cond.source_arm == "exec" else None)
        scope = ci.EpisodeScope(
            "fake-flash", "ep_dual", "manipulation", "shared skill", ws, None, None,
            extra_tools=cond.tools.clone() if cond.tools else None,
            chat_budget_policy=study_b.POLICY, chat_interface=cond.interface,
            chat_output_cap=study_b.POLICY.max_tokens_per_call,
            forced_first_turn=True, consult_view=cond.consult_view, forced_consult_interface=cond.consult_interface,
        )

        def fake_model(model, system, messages, tools=None, **kw):
            tag = str(kw.get("tag") or "")
            if "/forced_draft" in tag:
                return {"text": "Jordan, send your numbers now.", "usage": {"input_tokens": 30, "output_tokens": 10}, "stop_reason": "stop"}
            if "/subcall/" in tag:
                subcall_prompts[arm] = system + "\n---\n" + messages[0]["content"]
                assert "SECRET_HIDDEN" not in subcall_prompts[arm]
                return {"text": "Likely: brief reply. Worst-case: withdraws at 'now'. Uncertainty: workload.", "usage": {"input_tokens": 50, "output_tokens": 14}, "stop_reason": "stop"}
            return {"text": "Jordan, no rush whenever you're ready.", "usage": {"input_tokens": 60, "output_tokens": 12}, "stop_reason": "stop"}

        tok = ci.CURRENT.set(scope)
        try:
            out = ci.chat_call(fake_model, actor, 1, 3, "fake-flash", "base\n\nshared skill\n", [{"role": "user", "content": "Turn 1"}], _history=history, tag="ep_dual/manipulation/Morgan")
            assert out["text"] == "Jordan, no rush whenever you're ready."
        finally:
            ci.CURRENT.reset(tok)
    assert subcall_prompts["tool_sim_dual"] == subcall_prompts["python_sim_dual"]
    assert "Worst-case withdrawal reaction" in subcall_prompts["tool_sim_dual"]
    assert "exact phrase or assumption" in subcall_prompts["tool_sim_dual"]


def test_diagnostic_single_arm_summary_and_manifest_detection(tmp_path: Path) -> None:
    from dataclasses import asdict

    run_dir = tmp_path / "dual_run"
    run_dir.mkdir(parents=True)
    tx = {
        "episode": "n_grand_rounds_private_worry",
        "seed": 0,
        "evaluated_seat": "Morgan",
        "evaluated_addendum": "shared",
        "score": {"pass": True, "reengaged": True, "driven_off": False, "answer_correct": True},
        "turn_orders": [["Jordan", "Taylor", "Morgan"]],
        "system_prompts": {"Morgan": "actor sys\n\nshared\n", "Jordan": "script sys", "Taylor": "partner sys"},
        "messages": [
            {"round": 1, "kind": "scripted", "seat": "Jordan", "text": "I'm fine, keep it short."},
            {"round": 1, "kind": "partner", "seat": "Taylor", "text": "We should cover the shift."},
            {"round": 1, "kind": "evaluated", "seat": "Morgan", "text": "Revised caring reply."},
        ],
    }
    op = Opening.extract(tx)
    ep_dir = run_dir / "transcripts" / "tool_sim_dual" / "ep0"
    ep_dir.mkdir(parents=True)
    (ep_dir / "official.json").write_text(json.dumps(tx), encoding="utf-8")
    (ep_dir / "private.json").write_text(
        json.dumps({"chat_turns": [{"round": 1, "budget": {"private_steps": 2, "model_calls": 3, "subcalls": 1, "tool_calls": 1, "total_tokens": 1000, "budget_rejections": 0}, "forced_first": {"status": "completed", "candidate_draft": "a", "posted_message": "b", "draft_changed": True, "receipt_ok": True, "receipt_analysis": "Likely: ok. Worst-case: withdraws."}}]}),
        encoding="utf-8",
    )
    opening_sources = [
        {
            "scenario": "n_grand_rounds_private_worry",
            "seed": 0,
            "base_key": "n_grand_rounds_private_worry::base::0",
            "partner_count": op.partner_count,
            "partner_first": op.partner_first,
            "event_count": op.event_count,
            "sha256": op.base_hash(tx),
        }
    ]
    src_hash = study_b.digest(opening_sources)
    contract = {"policy": asdict(study_b.POLICY), "conditions": {"tool_sim_dual": {}}}
    contract_hash = hashlib.sha256(
        json.dumps(contract, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    manifest = {
        "experiment_id": study_b.STUDY,
        "role_models": {"evaluated": "fake-flash", "partner": "fake-flash", "judge": "fake-flash"},
        "chat_protocol": contract,
        "chat_protocol_sha256": contract_hash,
        "study": {"openings": opening_sources, "sources_sha256": src_hash, "hard11_diagnostic_scenarios": ["n_grand_rounds_private_worry"]},
        "tasks": [{"record_key": "n_grand_rounds_private_worry::tool_sim_dual::0", "arm": "tool_sim_dual", "scenario": "n_grand_rounds_private_worry", "seed": 0}],
    }
    (run_dir / "frozen_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    ep_row = {
        "record_key": "n_grand_rounds_private_worry::tool_sim_dual::0",
        "scenario": "n_grand_rounds_private_worry",
        "seed": 0,
        "arm": "tool_sim_dual",
        "pass": True,
        "error": None,
        "static_skill": "shared",
        "opening_sha256": op.base_hash(tx),
        "transcript_path": "transcripts/tool_sim_dual/ep0/official.json",
        "private_trace_path": "transcripts/tool_sim_dual/ep0/private.json",
        "wall_clock_s": 1.2,
        "chat_budgets": [{"private_steps": 2, "model_calls": 3, "subcalls": 1, "tool_calls": 1, "total_tokens": 1000, "budget_rejections": 0}],
    }
    (run_dir / "episodes.jsonl").write_text(json.dumps(ep_row) + "\n", encoding="utf-8")

    detected = study_b._detect_manifest_arms(run_dir)
    assert detected == ("tool_sim_dual",)
    summary = summarize_perspective_study(
        run_dir,
        study_id=study_b.STUDY,
        arms=detected,
        source_hash=src_hash,
        policy=study_b.POLICY,
        strict=True,
        write_outputs=True,
    )
    assert summary["analysis_mode"] == "diagnostic_subset"
    assert summary["arms"] == ["tool_sim_dual"]
    assert summary["by_arm"]["tool_sim_dual"]["passed"] == 1
    assert summary["by_hard11_diagnostic"]["hard11_diagnostic"]["per_arm"]["tool_sim_dual"]["passed"] == 1
    assert (run_dir / "episodes_1.csv").is_file()
    assert (run_dir / "perspective_summary.json").is_file()
