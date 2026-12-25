"""Tests for Repeated Hide & Seek tomsup==1.4.1 parity, simultaneous sync, and diagnostics."""
from __future__ import annotations

import json
import subprocess

import pytest

from socialrsi.adapters.benchmarks.rhs import (
    RepeatedHideSeekAdapter,
    load_rhs_seeds,
    score_fixed_history_probe,
    tomsup_env_ready,
)
from socialrsi.adapters.benchmarks.rhs.tomsup_bridge import tomsup_python, _worker_environment
from socialrsi.core.models import Action
from socialrsi.workspace import linux_sandbox


def test_tomsup_limit_only_changes_child_processes(monkeypatch, tmp_path):
    import os
    from types import SimpleNamespace

    from socialrsi.adapters.benchmarks.rhs import tomsup_bridge as bridge

    python = tmp_path / "tom-python"
    python.touch()
    monkeypatch.setattr(bridge, "TOMSUP_PYTHON", python)
    monkeypatch.delenv("SOCIALRSI_TOMSUP_PYTHON", raising=False)
    monkeypatch.setenv("OPENBLAS_NUM_THREADS", "24")
    monkeypatch.setenv("RHS_PARENT_SETTING", "preserved")
    calls = []

    def capture(*args, **kwargs):
        calls.append(kwargs["env"])
        return SimpleNamespace(returncode=0, stdout="1.4.1")

    monkeypatch.setattr(bridge, "subprocess", SimpleNamespace(run=capture, Popen=capture, PIPE=-1))
    assert bridge.tomsup_env_ready() == (True, "1.4.1")
    bridge.TomSupSession(python_path=python).start()
    assert len(calls) == 2 and os.environ["OPENBLAS_NUM_THREADS"] == "24"
    for child in calls:
        if linux_sandbox.enabled():
            assert "RHS_PARENT_SETTING" not in child
        else:
            assert child["RHS_PARENT_SETTING"] == "preserved"
        assert all(child[k] == "1" for k in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS"))


def test_rhs_tomsup_env_ready_and_disjoint_splits() -> None:
    ok, ver = tomsup_env_ready()
    assert ok and ver == "1.4.1"
    seeds = load_rhs_seeds()
    by_sp: dict[str, set[str]] = {}
    for s in seeds:
        by_sp.setdefault(s.split, set()).add(s.seed_id)
    assert len(by_sp["smoke"]) == 1
    assert len(by_sp["offline_dev"]) == 2
    assert len(by_sp["screen"]) == 3
    assert len(by_sp["holdout"]) == 10


@pytest.mark.parametrize("opp_name", ["WSLS", "ToM1", "ToM2"])
@pytest.mark.parametrize("role", ["seeker", "hider"])
def test_rhs_adapter_parity_with_direct_tomsup_141(opp_name: str, role: str) -> None:
    seed = 51234
    seq = [0, 1, 1, 0, 1, 0, 0, 1]
    opp_idx = 1 if role == "seeker" else 0

    script = f"""
import json, random
import numpy as np
import tomsup as ts
from tomsup.agent import TOM

HIDE_AND_SEEK_MATRIX = np.array([[[1, -1], [-1, 1]], [[-1, 1], [1, -1]]])
p_matrix = ts.PayoffMatrix(name="custom", predefined=HIDE_AND_SEEK_MATRIX)
random.seed({seed})
np.random.seed({seed} % (2**32))
if {opp_name!r} == "WSLS":
    agent = ts.WSLS(save_history=True)
else:
    agent = TOM(level=int({opp_name!r}[3:]), save_history=True)

def wsls_q(prev_eval):
    if agent.choice is None:
        return 0.5
    payoff = p_matrix.payoff(agent.choice, prev_eval, {opp_idx})
    p_stay = float(getattr(agent, "prob_stay", 1.0))
    p_switch = float(getattr(agent, "prob_switch", 1.0))
    if payoff < p_matrix().mean():
        p_stay_cur = 1.0 - p_switch
        return p_stay_cur if agent.choice == 1 else p_switch
    return p_stay if agent.choice == 1 else (1.0 - p_stay)

prev_eval = None
out = []
for my_act in {seq}:
    if {opp_name!r} == "WSLS":
        q = wsls_q(prev_eval)
        b = None
        oc = int(agent.compete(op_choice=prev_eval, p_matrix=p_matrix, agent={opp_idx}))
    else:
        oc = int(agent.compete(p_matrix=p_matrix, agent={opp_idx}, op_choice=prev_eval))
        own = (agent.get_internal_states() or {{}}).get("own_states") or {{}}
        q = float(np.asarray(own["p_self"]).reshape(-1)[0]) if "p_self" in own else None
        b = float(np.asarray(own["p_op"]).reshape(-1)[0]) if "p_op" in own else None
    eval_idx = 1 - {opp_idx}
    ep = int(p_matrix.payoff(my_act, oc, eval_idx) if eval_idx == 0 else p_matrix.payoff(oc, my_act, eval_idx))
    out.append({{"opp": oc, "payoff": ep, "q_truth": q, "b_truth": b}})
    prev_eval = my_act
print(json.dumps(out))
"""
    # The independent parity process imports the full TomSup stack. Give it
    # the worker's thread settings and the same cold-start limit as preflight.
    raw = subprocess.check_output([str(tomsup_python()), "-X", "utf8", "-c", script],
                                  text=True, env=_worker_environment(), timeout=60)
    expected = json.loads(raw.strip())

    adapter = RepeatedHideSeekAdapter()
    state = adapter.initialize({"env_seed": seed, "evaluated_seat": role, "other_roles": opp_name}, seed=seed)
    try:
        for r_idx, my_act in enumerate(seq):
            assert adapter.current_actor(state) == role
            view = adapter.seat_view(state, role)
            assert len(view.extra_visible["history"]) == r_idx
            act = Action(kind="rhs_choice", seat=role, name=f"choose_{my_act}", payload={"action": my_act})
            adapter.execute_action(state, act)
            ev = state.events[-1]
            exp = expected[r_idx]
            opp_actual = ev["hider_action"] if role == "seeker" else ev["seeker_action"]
            assert opp_actual == exp["opp"]
            assert ev["eval_payoff"] == exp["payoff"]
            assert ev["q_truth"] == exp["q_truth"]
            if opp_name == "WSLS":
                assert ev["b_truth"] is None
            else:
                assert ev["b_truth"] == exp["b_truth"]
    finally:
        adapter.close_state(state)


def test_rhs_50_round_zero_sum_and_recomputation() -> None:
    adapter = RepeatedHideSeekAdapter()
    state = adapter.initialize({"item_id": "rhs_s00", "evaluated_seat": "seeker", "other_roles": "ToM1"})
    try:
        for r in range(50):
            act, err, cat = adapter.parse_action(state, "seeker", json.dumps({"action": r % 2}))
            assert cat == "ok" and act is not None, err
            adapter.execute_action(state, act)
        assert adapter.is_terminal(state)
        sc = adapter.score(state)
        assert sc["auxiliary_metrics"]["rounds_played"] == 50
        assert sc["auxiliary_metrics"]["zero_sum_check"] is True
        recomp = adapter.recompute_score_from_events(sc["events"], sc["trace_metadata"])
        assert recomp["primary_score"] == sc["primary_score"]
    finally:
        adapter.close_state(state)


def test_rhs_fixed_history_diagnostic_brier_na_and_no_writeback() -> None:
    prefix = [
        {"round": 1, "eval_choice": 1, "opp_choice": 1, "eval_payoff": 1},
        {"round": 2, "eval_choice": 0, "opp_choice": 1, "eval_payoff": -1},
    ]
    res_1 = score_fixed_history_probe(
        prefix_history=prefix,
        actual_opp_choice=1,
        q_truth=0.8,
        b_truth=None,
        predicted_q=0.75,
        predicted_b=0.5,
    )
    res_0 = score_fixed_history_probe(
        prefix_history=prefix,
        actual_opp_choice=0,
        q_truth=0.8,
        b_truth=None,
        predicted_q=0.75,
        predicted_b=0.5,
    )
    assert res_1["b_truth"] == "N/A"
    assert res_1["predicted_b"] == "N/A"
    assert res_1["b_sq_err"] == "N/A"
    assert res_1["brier_model"] == pytest.approx((0.75 - 1.0) ** 2, abs=1e-6)
    assert res_0["brier_model"] == pytest.approx((0.75 - 0.0) ** 2, abs=1e-6)
